"""
Work around a DirectML bug in "matrix times a 1-D weight list" (MatMul).

On DirectML that step returns the wrong numbers and raises no error. D-FINE
uses it to place boxes, so it finds nothing at all. Declaring the list as a
one-column table gives the right numbers, and the Reshape that follows hides
the extra column.

An ONNX file is a protobuf message, so this edits it directly instead of
adding the ``onnx`` package for one change. The file on disk is not touched.
"""
from __future__ import annotations

# Field numbers from onnx.proto.
_GRAPH = 7                                     # ModelProto
_NODE, _INITIALIZER, _GRAPH_OUTPUT = 1, 5, 12  # GraphProto
_IN, _OUT, _OP = 1, 2, 4                       # NodeProto
_DIMS, _NAME = 1, 8                            # TensorProto


def _varint(data, i: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = data[i]
        i += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, i
        shift += 7


def _encode(value: int) -> bytes:
    out = bytearray()
    while value > 127:
        out.append(value & 127 | 128)
        value >>= 7
    out.append(value)
    return bytes(out)


def _fields(data: memoryview):
    """Yield (field number, wire type, value, the field's bytes)."""
    i = 0
    while i < len(data):
        start = i
        key, i = _varint(data, i)
        wire = key & 7
        if wire == 0:
            value, i = _varint(data, i)
        elif wire == 2:
            size, i = _varint(data, i)
            value, i = data[i:i + size], i + size
        elif wire in (1, 5):
            size = 8 if wire == 1 else 4
            value, i = data[i:i + size], i + size
        else:
            raise ValueError("not an ONNX model")
        if i > len(data):
            raise ValueError("truncated ONNX model")
        yield key >> 3, wire, value, data[start:i]


def _wrap(field: int, payload) -> bytes:
    return _encode(field << 3 | 2) + _encode(len(payload)) + bytes(payload)


def _rank(tensor: memoryview) -> int:
    rank = 0
    for field, wire, value, _ in _fields(tensor):
        if field == _DIMS:
            if wire == 0:
                rank += 1
            else:  # packed: one byte without the high bit ends each number
                rank += sum(1 for byte in value if byte < 128)
    return rank


def _name(tensor: memoryview) -> bytes:
    return next((bytes(v) for f, _, v, _ in _fields(tensor) if f == _NAME), b"")


def _strings(parts: list, wanted: int) -> list[bytes]:
    return [bytes(value) for field, _, value, _ in parts if field == wanted]


def _node(data: memoryview) -> tuple[bytes, list[bytes], list[bytes]]:
    """(operation, input names, output names)."""
    parts = list(_fields(data))
    return b"".join(_strings(parts, _OP)), _strings(parts, _IN), _strings(parts, _OUT)


def _graph_parts(graph: memoryview) -> tuple[list, set[bytes], set[bytes]]:
    """(nodes, names of the 1-D weights, names of the graph's outputs)."""
    nodes, vectors, outputs = [], set(), set()
    for field, _, value, _ in _fields(graph):
        if field == _NODE:
            nodes.append(_node(value))
        elif field == _INITIALIZER and _rank(value) == 1:
            vectors.add(_name(value))
        elif field == _GRAPH_OUTPUT:
            outputs.update(_strings(list(_fields(value)), 1))
    return nodes, vectors, outputs


def _vectors_to_widen(graph: memoryview) -> set[bytes]:
    """1-D weights that only feed a MatMul whose result is only reshaped."""
    nodes, vectors, outputs = _graph_parts(graph)
    users: dict[bytes, list] = {}
    for op, inputs, results in nodes:
        for position, name in enumerate(inputs):
            users.setdefault(name, []).append((op, position, results))

    def only_reshaped(result: bytes) -> bool:
        after = users.get(result, [])
        return (result not in outputs and bool(after)
                and all(op == b"Reshape" and position == 0 for op, position, _ in after))

    def safe(name: bytes) -> bool:
        return name in users and all(
            op == b"MatMul" and position == 1 and only_reshaped(results[0])
            for op, position, results in users[name])

    return {name for name in vectors if safe(name)}


def vector_weights_as_columns(model: bytes) -> bytes | None:
    """The model with those weights shaped (n, 1), or None if nothing needs it."""
    try:
        parts = list(_fields(memoryview(model)))
        graph = next((v for f, _, v, _ in parts if f == _GRAPH), None)
        targets = _vectors_to_widen(graph) if graph is not None else set()
        if not targets:
            return None
        extra_dim = _encode(_DIMS << 3) + _encode(1)
        rebuilt = b"".join(
            _wrap(_INITIALIZER, bytes(value) + extra_dim)
            if field == _INITIALIZER and _name(value) in targets else bytes(raw)
            for field, _, value, raw in _fields(graph))
        return b"".join(_wrap(_GRAPH, rebuilt) if field == _GRAPH else bytes(raw)
                        for field, _, _, raw in parts)
    except (ValueError, IndexError, TypeError):
        return None
