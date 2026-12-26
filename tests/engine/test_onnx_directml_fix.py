"""DirectML gets "matrix times a 1-D weight list" wrong; the loader rewrites it."""
import numpy as np
import pytest

from surveillance.engine.onnx_directml_fix import vector_weights_as_columns


def _varint(n):
    out = bytearray()
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    out.append(n)
    return bytes(out)


def _num(field, value):
    return _varint(field << 3) + _varint(value)


def _msg(field, payload):
    if isinstance(payload, str):
        payload = payload.encode()
    return _varint(field << 3 | 2) + _varint(len(payload)) + payload


def _info(name, shape):
    dims = b"".join(_msg(1, _num(1, d)) for d in shape)
    return _msg(1, name) + _msg(2, _msg(1, _num(1, 1) + _msg(2, dims)))


def _tensor(name, values, kind):
    data = np.asarray(values)
    return (b"".join(_num(1, d) for d in data.shape) + _num(2, kind) + _msg(8, name)
            + _msg(9, data.tobytes()))


def _node(op, inputs, output):
    return b"".join(_msg(1, i) for i in inputs) + _msg(2, output) + _msg(4, op)


def _model(then="Reshape"):
    """x (2, 3) times a list of 3 weights, then ``then``."""
    second = (_node("Reshape", ["m", "shape"], "y") if then == "Reshape"
              else _node("Relu", ["m"], "y"))
    graph = (
        _msg(1, _node("MatMul", ["x", "w"], "m")) + _msg(1, second) + _msg(2, "g")
        + _msg(5, _tensor("w", np.array([1, 2, 3], np.float32), 1))
        + _msg(5, _tensor("shape", np.array([1, 2], np.int64), 7))
        + _msg(11, _info("x", [2, 3]))
        + _msg(12, _info("y", [1, 2] if then == "Reshape" else [2]))
    )
    return _num(1, 8) + _msg(7, graph) + _msg(8, _num(2, 13))


def test_the_weight_list_becomes_one_column_and_the_answer_is_the_same():
    ort = pytest.importorskip("onnxruntime")
    original = _model()
    patched = vector_weights_as_columns(original)

    assert patched is not None and patched != original
    x = np.arange(6, dtype=np.float32).reshape(2, 3)
    results = [ort.InferenceSession(m, providers=["CPUExecutionProvider"]).run(None, {"x": x})[0]
               for m in (original, patched)]
    np.testing.assert_array_equal(results[0], results[1])


def test_a_result_that_is_not_reshaped_is_left_alone():
    # Without the Reshape the extra column would change the output's shape.
    assert vector_weights_as_columns(_model(then="Relu")) is None


def test_a_file_that_is_not_a_model_is_left_alone():
    assert vector_weights_as_columns(b"not an onnx file") is None
