"""Explicit, offline numerical probes of installed Tiangong, no enterprise data."""

import json
import subprocess
import tempfile
from pathlib import Path
from uuid import UUID


def generate(n=2, waste=False):
    def uid(i):
        return (
            str(UUID(int=i, version=4))
            if i != 8
            else "adcb79f3-89cf-45fb-b0b2-65558cb2af26"
        )

    def ver(i):
        return "03.01.004" if i == 8 else "01.00.000"

    def ref(i):
        return {"@refObjectId": uid(i), "@version": ver(i)}

    def doc(t, i, info, rest):
        info["dataSetInformation"] = {
            "common:UUID": uid(i),
            "name": {"baseName": {"@xml:lang": "en", "#text": "synthetic"}},
        }
        return {
            ("flowProperty" if t == "flowProperties" else t) + "DataSet": {
                t + "Information": info,
                "administrativeInformation": {
                    "publicationAndOwnership": {"common:dataSetVersion": ver(i)}
                },
                **rest,
            }
        }

    def qr(k, v):
        return {"quantitativeReference": {"referenceToReference" + k: v}}

    def ex(i, f, d="Output"):
        return {
            "@dataSetInternalID": str(i),
            "meanAmount": "1",
            "resultingAmount": "1",
            "exchangeDirection": d,
            "referenceToFlowDataSet": ref(f),
            **({"quantitativeReference": True} if i == 1 else {}),
        }

    def inst(i):
        return {
            "@dataSetInternalID": str(i),
            "@multiplicationFactor": "1",
            "referenceToProcess": ref(i),
        }

    ins = [inst(1)]
    exchange = [ex(1, 7)] + [ex(i, 8) for i in range(2, n + 1)]
    ds = []
    if waste:
        exchange.append(ex(n + 1, 9))
        ins[0]["connections"] = {
            "outputExchange": [
                {
                    "@flowUUID": uid(9),
                    "@version": ver(9),
                    "downstreamProcess": [
                        {"@id": "2", "@flowUUID": uid(9), "@version": ver(9)}
                    ],
                }
            ]
        }
        ins.append(inst(2))
        ds.append(
            doc(
                "process",
                2,
                qr("Flow", "1"),
                {"exchanges": {"exchange": [ex(1, 9, "Input"), ex(2, 8)]}},
            )
        )
    model = doc(
        "lifeCycleModel",
        3,
        {**qr("Process", 1), "technology": {"processes": {"processInstance": ins}}},
        {},
    )
    ds.append(doc("process", 1, qr("Flow", "1"), {"exchanges": {"exchange": exchange}}))
    for i in [7, 8, 9] if waste else [7, 8]:
        ds.append(
            doc(
                "flow",
                i,
                qr("FlowProperty", "0"),
                {
                    "modellingAndValidation": {
                        "LCIMethod": {
                            "typeOfDataSet": {
                                7: "Product flow",
                                8: "Elementary flow",
                                9: "Waste flow",
                            }[i]
                        }
                    },
                    "flowProperties": {
                        "flowProperty": [
                            {
                                "@dataSetInternalID": "0",
                                "referenceToFlowPropertyDataSet": ref(4),
                                "meanValue": "1",
                            }
                        ]
                    },
                },
            )
        )
    ds += [
        doc("flowProperties", 4, qr("UnitGroup", ref(5)), {}),
        doc(
            "unitGroup",
            5,
            qr("Unit", "0"),
            {
                "units": {
                    "unit": [
                        {"@dataSetInternalID": "0", "name": "kg", "meanValue": "1"}
                    ]
                }
            },
        ),
    ]
    return {
        "model": model,
        "datasets": ds,
        "methods": [
            {"id": "6209b35f-9447-40b5-b68c-a1099e3674a0", "version": "01.00.000"}
        ],
        "allowRemoteLookup": False,
    }


def run(folder, n, waste, limit, methods=None):
    folder.mkdir()
    req = generate(n, waste)
    if methods is not None:
        req["methods"] = methods
    for i, d in enumerate([req["model"], *req["datasets"]]):
        file = folder / f"{i}.json"
        file.write_text(json.dumps(d))
        d.clear()
        d["file"] = file.name
    req["limits"] = {"maxArtifactBytes": 33554432}
    if limit:
        req["limits"]["maxExchanges"] = limit
    (folder / "request.json").write_text(json.dumps(req))
    for cmd in [
        [
            "dataset",
            "model",
            "prepare",
            "--input",
            "request.json",
            "--output",
            "model.json",
        ],
        [
            "dataset",
            "model",
            "calculate",
            "--file",
            "model.json",
            "--output-dir",
            "run",
        ],
        [
            "calculation",
            "result",
            "--dir",
            "run",
            "--kind",
            "lcia",
            "--output",
            "run/lcia_25.json",
        ],
    ]:
        p = subprocess.run(
            ["tiangong-lca", *cmd, "--json"], cwd=folder, capture_output=True, text=True
        )
        if p.returncode:
            return json.loads(p.stdout or p.stderr)["summary"]
    return json.loads((folder / "run/result.json").read_text())["h"]


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        for name, n, waste, budget, expected in [
            ("base", 2, False, 0, [1.0]),
            ("default", 4097, False, 0, "study_exchange_limit"),
            ("raised", 4097, False, 8192, [4096.0]),
            ("waste", 2, True, 0, "study_consumed_reference_unsupported"),
        ]:
            folder = Path(temp) / name
            result = run(folder, n, waste, budget)
            if not (
                expected in result
                if isinstance(expected, str) and isinstance(result, str)
                else expected == result
            ):
                raise RuntimeError(f"{name}: recheck installed engine: {result}")
            if isinstance(result, list):
                subprocess.run(
                    [
                        str(Path(__file__).resolve().parents[1] / "infra/bin/lca-check"),
                        str(folder / "run"),
                    ],
                    check=True,
                    stdout=subprocess.DEVNULL,
                )
            print(name, expected)
