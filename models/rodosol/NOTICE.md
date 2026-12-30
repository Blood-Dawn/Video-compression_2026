# Plate reader trained on RodoSol-ALPR

`rodosol_s_v2.onnx` and `rodosol_s_v2_plate_config.yaml` are the plate reader
SVCS offers as "Brazilian plates". It is the `cct-s-v2-global` model from
[fast-plate-ocr](https://github.com/ankandrew/fast-plate-ocr) (MIT) by
ankandrew, further trained by Kheiven D'Haiti on the training split of
RodoSol-ALPR.

## Credit

RodoSol-ALPR was introduced in:

> R. Laroca, E. V. Cardoso, D. R. Lucio, V. Estevam and D. Menotti,
> "On the Cross-dataset Generalization in License Plate Recognition",
> VISAPP 2022, pp. 166-178. https://doi.org/10.5220/0010846800003124

Rayson Laroca gave permission to share this trained model in SVCS with credit.

## Terms

RodoSol-ALPR is licensed for academic, non-commercial use. These two files are
shared on the same basis: **they are not covered by the AGPL licence of the
rest of SVCS, and they may not be used commercially.** If you reuse them, cite
the paper above. No picture or annotation from the dataset is in this
repository.
