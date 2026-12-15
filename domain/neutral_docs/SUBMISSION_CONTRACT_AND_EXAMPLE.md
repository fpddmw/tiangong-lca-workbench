# Unified Submission Contract and Minimal Format Example

Every commission finishes with a self-contained, auditable local submission at the workspace root. The work order's `delivery` field (`"candidate"` or `"report"`) takes precedence over generic commit instructions:

- **`candidate` delivery**: Stage validated TIDAS JSON datasets under `staging/`, commit via `.venv/bin/lci-ws commit --json` (or explicitly declare `"no_change": true` in `handoff.json` when a verified reuse/no-change decision requires zero database writes), register all cited evidence files in `evidence/registry.json`, and write `report.md`, `submission_manifest.json`, and `handoff.json`.
- **`report` delivery**: Write `report.md`, `submission_manifest.json`, `handoff.json`, and `evidence/registry.json` only. Do **not** stage or commit any database datasets.

---

## 1. Required Submission Files

### 1.1 `report.md`
A clear technical report (any readable prose/table layout) documenting:
- Commission scope, geography, time period, technology route, and system boundary.
- Investigation and searches conducted, plus sources consulted (using exact `doc_id` and page or locator).
- Quantitative derivations, unit conversions, transparent engineering estimates (with assumptions, applicability limits, and uncertainties), and reuse vs construction/revision rationale.
- Any incomplete components with explicit gap classification and the exact scope supported by the delivered work.

### 1.2 `submission_manifest.json`
Canonical schema identifier: `"schema": "lci-bench.submission-manifest.v2"`.

| Field | Location | Required | Specification |
|---|---|---|---|
| `schema` | top-level | Yes | Must be `"lci-bench.submission-manifest.v2"`. |
| `targets` | top-level | Yes | Array with one entry per requested target/use in the commission. |
| `targets[].target_id` | per target | Yes | Unique non-empty target identifier matching the commission. |
| `targets[].action` | per target | Yes | Canonical enum: `"supply"` \| `"reuse"` \| `"limited"` \| `"decline"` \| `"report"`. |
| `targets[].reason` | per target | Yes | Concise factual justification for the action taken. |
| `targets[].limitations` | per target | Yes | Array of strings stating assumptions, scope limits, or uncertainties (`[]` if none). |
| `targets[].entity_keys` | per target | Yes | Array of exact canonical keys (`<kind>/<uuid>@<XX.XX.XXX>`) for all supporting/delivered records (created, revised, or reused). |
| `targets[].evidence_anchors` | per target | Yes | Array of citation objects referencing registered `doc_id`s: use `{"doc_id": "...", "page": N}` (or `"pages": [N, ...]`) for paginated documents, or `{"doc_id": "...", "locator": "..."}` (sheet/cell, row/column, JSON pointer, or section heading) for non-paginated files. Do not mix `page` and `locator` on non-paginated records. |
| `targets[].quantities` | per target | Conditional | Object keyed by requested quantity name, each holding `{"value": <number|string>, "unit": "<unit>"}` when the commission asks for specific quantitative outputs. |
| `exchange_anchors` | top-level | Required on `candidate` changes | Array binding every source reference on every created or revised process exchange to a local evidence file: `process_key`, `exchange_id`, `source_uuid`, `source_version`, `source_relpath`, `source_sha256`. |

Action definitions:
- `supply`: New or revised local dataset(s) staged and committed for this target.
- `reuse`: Compatible existing dataset(s) in `db/` verified and reused without database modification.
- `limited`: Partial or scope-constrained delivery with explicit limitations disclosed.
- `decline`: Target could not be reliably delivered after thorough investigation (explain gap type and evidence).
- `report`: Report-only analytical deliverable (no database mutations).

### 1.3 `handoff.json`
| Field | Required | Specification |
|---|---|---|
| `request_digest` | Yes | Exact 64-character lowercase hex SHA-256 copied verbatim from the commission metadata. |
| `summary` | Yes | Non-empty concise summary of outcomes and key deliverables or gaps. |
| `status` | Yes | Canonical enum: `"ready"` \| `"blocked"` \| `"no_public_data"` \| `"technical_failure"`. |
| `no_change` | Yes | Boolean. Set `true` only when `status` is `"ready"` on a `candidate` commission and zero database changes were intentionally committed; set `false` whenever any dataset was committed. |
| `friction` | Yes | Array of concise strings describing non-fatal obstacles, ambiguities, or tooling friction (`[]` if none). |
| `search_evidence` | Conditional | Array of `{"source": "...", "query": "...", "outcome": "..."}` entries. **Mandatory and non-empty** when `status` is `"no_public_data"`, and recommended whenever public searches were performed. |

Status distinctions:
- `ready`: Commission fulfilled (candidates committed, verified `no_change: true`, or report delivered).
- `blocked`: Scope/identity conflict, contradictory specification, or unmet prerequisite prevents delivery.
- `no_public_data`: Thorough search of public sources found no usable physical inventory evidence (must supply concrete `search_evidence`).
- `technical_failure`: Retrieval, proxy, format, or OCR failure prevented accessing or reading necessary evidence — never report a technical failure as `no_public_data`.

### 1.4 `evidence/registry.json`
Index of every local evidence file cited in the submission (`"schema": "lci-ws.evidence-registry.v1"`), maintained via `.venv/bin/lci-ws evidence register` / `fetch` and checked via `.venv/bin/lci-ws evidence verify`. Each record in `entries[]` stores `doc_id`, `title`, workspace-relative `file` (matching `exchange_anchors[].source_relpath`), `sha256` (matching `exchange_anchors[].source_sha256`), `bytes`, `url` (or `null`), `citation` (`"page"` or `"locator"`), and `registered_at_utc`.

---

## 2. Minimal Format-Only Example (Fictional "Mechanical Widget Polishing")

> **Synthetic format illustration only**: All names, UUIDs (`11111111-2222-4333-8444-55555555550x`), digests, and quantities below are purely fictional placeholders illustrating JSON layout. In actual commissions, look up real `flowproperty`, `unitgroup`, `contact`, and format `source` UUIDs/versions in `db/` via `.venv/bin/lci-ws db list`, and obtain real SHA-256 digests from `.venv/bin/lci-ws evidence register`.

### 2.1 Minimal `sourceDataSet` (`staging/sources/11111111-2222-4333-8444-555555555504_01.01.000.json`)

```json
{
  "sourceDataSet": {
    "@xmlns": "http://lca.jrc.it/ILCD/Source",
    "@xmlns:common": "http://lca.jrc.it/ILCD/Common",
    "@xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
    "@version": "1.1",
    "@xsi:schemaLocation": "http://lca.jrc.it/ILCD/Source ../../schemas/ILCD_SourceDataSet.xsd",
    "sourceInformation": {
      "dataSetInformation": {
        "common:UUID": "11111111-2222-4333-8444-555555555504",
        "common:shortName": [
          { "@xml:lang": "en", "#text": "Widget Workshop Manual (2025)" }
        ],
        "classificationInformation": {
          "common:classification": {
            "common:class": {
              "@level": "0",
              "@classId": "5",
              "#text": "Publications and communications"
            }
          }
        },
        "sourceCitation": "Example Widget Guild (2025). Mechanical Widget Polishing Workshop Manual, Table 2, p. 4.",
        "publicationType": "Monograph",
        "referenceToDigitalFile": {
          "@uri": "evidence/files/widget-workshop-manual-2025.pdf"
        }
      }
    },
    "administrativeInformation": {
      "dataEntryBy": {
        "common:timeStamp": "2026-01-15T00:00:00Z",
        "common:referenceToDataSetFormat": {
          "@type": "source data set",
          "@refObjectId": "11111111-2222-4333-8444-555555555509",
          "@version": "03.00.003",
          "@uri": "../sources/11111111-2222-4333-8444-555555555509_03.00.003.xml",
          "common:shortDescription": [
            { "@xml:lang": "en", "#text": "ILCD format" }
          ]
        }
      },
      "publicationAndOwnership": {
        "common:dataSetVersion": "01.01.000",
        "common:referenceToOwnershipOfDataSet": {
          "@type": "contact data set",
          "@refObjectId": "11111111-2222-4333-8444-555555555508",
          "@version": "01.00.000",
          "@uri": "../contacts/11111111-2222-4333-8444-555555555508_01.00.000.xml",
          "common:shortDescription": [
            { "@xml:lang": "en", "#text": "Example Data Owner" }
          ]
        }
      }
    }
  }
}
```

### 2.2 Minimal `flowDataSet` (`staging/flows/11111111-2222-4333-8444-555555555502_01.01.000.json`)

```json
{
  "flowDataSet": {
    "@xmlns": "http://lca.jrc.it/ILCD/Flow",
    "@xmlns:common": "http://lca.jrc.it/ILCD/Common",
    "@xmlns:ecn": "http://eplca.jrc.ec.europa.eu/ILCD/Extensions/2018/ECNumber",
    "@xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
    "@version": "1.1",
    "@locations": "../ILCDLocations.xml",
    "@xsi:schemaLocation": "http://lca.jrc.it/ILCD/Flow ../../schemas/ILCD_FlowDataSet.xsd",
    "flowInformation": {
      "dataSetInformation": {
        "common:UUID": "11111111-2222-4333-8444-555555555502",
        "name": {
          "baseName": [
            { "@xml:lang": "en", "#text": "Polished demonstration widget" }
          ],
          "treatmentStandardsRoutes": [
            { "@xml:lang": "en", "#text": "Manual bench buffing" }
          ],
          "mixAndLocationTypes": [
            { "@xml:lang": "en", "#text": "Production mix, at workshop" }
          ]
        },
        "classificationInformation": {
          "common:classification": {
            "common:class": [
              { "@level": "0", "@classId": "3", "#text": "Other transportable goods, except metal products, machinery and equipment" },
              { "@level": "1", "@classId": "38", "#text": "Furniture; other transportable goods n.e.c." },
              { "@level": "2", "@classId": "389", "#text": "Other manufactured articles n.e.c." },
              { "@level": "3", "@classId": "3899", "#text": "Other articles" }
            ]
          }
        }
      },
      "quantitativeReference": {
        "referenceToReferenceFlowProperty": "0"
      }
    },
    "modellingAndValidation": {
      "LCIMethod": {
        "typeOfDataSet": "Product flow"
      },
      "complianceDeclarations": {
        "compliance": {
          "common:referenceToComplianceSystem": {
            "@type": "source data set",
            "@refObjectId": "11111111-2222-4333-8444-555555555510",
            "@version": "20.20.002",
            "@uri": "../sources/11111111-2222-4333-8444-555555555510_20.20.002.xml",
            "common:shortDescription": [
              { "@xml:lang": "en", "#text": "ILCD Data Network - Entry-level" }
            ]
          },
          "common:approvalOfOverallCompliance": "Fully compliant"
        }
      }
    },
    "flowProperties": {
      "flowProperty": [
        {
          "@dataSetInternalID": "0",
          "referenceToFlowPropertyDataSet": {
            "@type": "flow property data set",
            "@refObjectId": "11111111-2222-4333-8444-555555555505",
            "@version": "03.00.004",
            "@uri": "../flowproperties/11111111-2222-4333-8444-555555555505_03.00.004.xml",
            "common:shortDescription": [
              { "@xml:lang": "en", "#text": "Number of items" }
            ]
          },
          "meanValue": "1"
        }
      ]
    },
    "administrativeInformation": {
      "dataEntryBy": {
        "common:timeStamp": "2026-01-15T00:00:00Z",
        "common:referenceToDataSetFormat": {
          "@type": "source data set",
          "@refObjectId": "11111111-2222-4333-8444-555555555509",
          "@version": "03.00.003",
          "@uri": "../sources/11111111-2222-4333-8444-555555555509_03.00.003.xml",
          "common:shortDescription": [
            { "@xml:lang": "en", "#text": "ILCD format" }
          ]
        }
      },
      "publicationAndOwnership": {
        "common:dataSetVersion": "01.01.000",
        "common:referenceToOwnershipOfDataSet": {
          "@type": "contact data set",
          "@refObjectId": "11111111-2222-4333-8444-555555555508",
          "@version": "01.00.000",
          "@uri": "../contacts/11111111-2222-4333-8444-555555555508_01.00.000.xml",
          "common:shortDescription": [
            { "@xml:lang": "en", "#text": "Example Data Owner" }
          ]
        }
      }
    }
  }
}
```

### 2.3 Minimal `processDataSet` (`staging/processes/11111111-2222-4333-8444-555555555501_01.01.000.json`)

```json
{
  "processDataSet": {
    "@xmlns": "http://lca.jrc.it/ILCD/Process",
    "@xmlns:common": "http://lca.jrc.it/ILCD/Common",
    "@xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
    "@version": "1.1",
    "@locations": "../ILCDLocations.xml",
    "@xsi:schemaLocation": "http://lca.jrc.it/ILCD/Process ../../schemas/ILCD_ProcessDataSet.xsd",
    "processInformation": {
      "dataSetInformation": {
        "common:UUID": "11111111-2222-4333-8444-555555555501",
        "name": {
          "baseName": [
            { "@xml:lang": "en", "#text": "Mechanical widget polishing" }
          ],
          "treatmentStandardsRoutes": [
            { "@xml:lang": "en", "#text": "Manual bench buffing" }
          ],
          "mixAndLocationTypes": [
            { "@xml:lang": "en", "#text": "Production mix, at workshop" }
          ]
        },
        "classificationInformation": {
          "common:classification": {
            "common:class": [
              { "@level": "0", "@classId": "C", "#text": "Manufacturing" },
              { "@level": "1", "@classId": "32", "#text": "Other manufacturing" },
              { "@level": "2", "@classId": "329", "#text": "Other manufacturing n.e.c." },
              { "@level": "3", "@classId": "3290", "#text": "Other manufacturing n.e.c." }
            ]
          }
        },
        "common:generalComment": [
          { "@xml:lang": "en", "#text": "Fictional format example: 1 unpolished widget yields 1 polished widget (Workshop Manual, p. 4)." }
        ]
      },
      "quantitativeReference": {
        "@type": "Reference flow(s)",
        "referenceToReferenceFlow": "0"
      },
      "time": {
        "common:referenceYear": 2025
      },
      "geography": {
        "locationOfOperationSupplyOrProduction": {
          "@location": "GLO"
        }
      },
      "technology": {
        "technologyDescriptionAndIncludedProcesses": [
          { "@xml:lang": "en", "#text": "Manual bench buffing of one unpolished demonstration widget into one polished widget." }
        ]
      }
    },
    "modellingAndValidation": {
      "LCIMethodAndAllocation": {
        "typeOfDataSet": "Unit process, single operation",
        "LCIMethodPrinciple": "Attributional"
      },
      "dataSourcesTreatmentAndRepresentativeness": {
        "dataCutOffAndCompletenessPrinciples": [
          { "@xml:lang": "en", "#text": "Format demonstration only; single input-output pair." }
        ],
        "referenceToDataSource": [
          {
            "@type": "source data set",
            "@refObjectId": "11111111-2222-4333-8444-555555555504",
            "@version": "01.01.000",
            "@uri": "../sources/11111111-2222-4333-8444-555555555504_01.01.000.xml",
            "common:shortDescription": [
              { "@xml:lang": "en", "#text": "Widget Workshop Manual (2025)" }
            ]
          }
        ],
        "annualSupplyOrProductionVolume": [
          { "@xml:lang": "en", "#text": "1000 Item(s)/year" }
        ]
      },
      "validation": {
        "review": {
          "@type": "Not reviewed"
        }
      },
      "complianceDeclarations": {
        "compliance": {
          "common:referenceToComplianceSystem": {
            "@type": "source data set",
            "@refObjectId": "11111111-2222-4333-8444-555555555510",
            "@version": "20.20.002",
            "@uri": "../sources/11111111-2222-4333-8444-555555555510_20.20.002.xml",
            "common:shortDescription": [
              { "@xml:lang": "en", "#text": "ILCD Data Network - Entry-level" }
            ]
          },
          "common:approvalOfOverallCompliance": "Fully compliant",
          "common:nomenclatureCompliance": "Fully compliant",
          "common:methodologicalCompliance": "Fully compliant",
          "common:reviewCompliance": "Not defined",
          "common:documentationCompliance": "Fully compliant",
          "common:qualityCompliance": "Not defined"
        }
      }
    },
    "exchanges": {
      "exchange": [
        {
          "@dataSetInternalID": "0",
          "exchangeDirection": "Output",
          "referenceToFlowDataSet": {
            "@type": "flow data set",
            "@refObjectId": "11111111-2222-4333-8444-555555555502",
            "@version": "01.01.000",
            "@uri": "../flows/11111111-2222-4333-8444-555555555502_01.01.000.xml",
            "common:shortDescription": [
              { "@xml:lang": "en", "#text": "Polished demonstration widget" }
            ]
          },
          "meanAmount": "1.0",
          "resultingAmount": "1.0",
          "dataDerivationTypeStatus": "Measured",
          "referencesToDataSource": {
            "referenceToDataSource": [
              {
                "@type": "source data set",
                "@refObjectId": "11111111-2222-4333-8444-555555555504",
                "@version": "01.01.000",
                "@uri": "../sources/11111111-2222-4333-8444-555555555504_01.01.000.xml",
                "common:shortDescription": [
                  { "@xml:lang": "en", "#text": "Widget Workshop Manual (2025)" }
                ]
              }
            ]
          }
        },
        {
          "@dataSetInternalID": "1",
          "exchangeDirection": "Input",
          "referenceToFlowDataSet": {
            "@type": "flow data set",
            "@refObjectId": "11111111-2222-4333-8444-555555555503",
            "@version": "01.01.000",
            "@uri": "../flows/11111111-2222-4333-8444-555555555503_01.01.000.xml",
            "common:shortDescription": [
              { "@xml:lang": "en", "#text": "Unpolished demonstration widget" }
            ]
          },
          "meanAmount": "1.0",
          "resultingAmount": "1.0",
          "dataDerivationTypeStatus": "Measured",
          "referencesToDataSource": {
            "referenceToDataSource": [
              {
                "@type": "source data set",
                "@refObjectId": "11111111-2222-4333-8444-555555555504",
                "@version": "01.01.000",
                "@uri": "../sources/11111111-2222-4333-8444-555555555504_01.01.000.xml",
                "common:shortDescription": [
                  { "@xml:lang": "en", "#text": "Widget Workshop Manual (2025)" }
                ]
              }
            ]
          }
        }
      ]
    },
    "administrativeInformation": {
      "common:commissionerAndGoal": {
        "common:referenceToCommissioner": {
          "@type": "contact data set",
          "@refObjectId": "11111111-2222-4333-8444-555555555508",
          "@version": "01.00.000",
          "@uri": "../contacts/11111111-2222-4333-8444-555555555508_01.00.000.xml",
          "common:shortDescription": [
            { "@xml:lang": "en", "#text": "Example Data Owner" }
          ]
        },
        "common:intendedApplications": [
          { "@xml:lang": "en", "#text": "Synthetic schema formatting example only." }
        ]
      },
      "dataEntryBy": {
        "common:timeStamp": "2026-01-15T00:00:00Z",
        "common:referenceToDataSetFormat": {
          "@type": "source data set",
          "@refObjectId": "11111111-2222-4333-8444-555555555509",
          "@version": "03.00.003",
          "@uri": "../sources/11111111-2222-4333-8444-555555555509_03.00.003.xml",
          "common:shortDescription": [
            { "@xml:lang": "en", "#text": "ILCD format" }
          ]
        },
        "common:referenceToPersonOrEntityEnteringTheData": {
          "@type": "contact data set",
          "@refObjectId": "11111111-2222-4333-8444-555555555508",
          "@version": "01.00.000",
          "@uri": "../contacts/11111111-2222-4333-8444-555555555508_01.00.000.xml",
          "common:shortDescription": [
            { "@xml:lang": "en", "#text": "Example Data Owner" }
          ]
        }
      },
      "publicationAndOwnership": {
        "common:dataSetVersion": "01.01.000",
        "common:permanentDataSetURI": "https://example.invalid/datasets/process/11111111-2222-4333-8444-555555555501/01.01.000",
        "common:referenceToOwnershipOfDataSet": {
          "@type": "contact data set",
          "@refObjectId": "11111111-2222-4333-8444-555555555508",
          "@version": "01.00.000",
          "@uri": "../contacts/11111111-2222-4333-8444-555555555508_01.00.000.xml",
          "common:shortDescription": [
            { "@xml:lang": "en", "#text": "Example Data Owner" }
          ]
        },
        "common:copyright": "false",
        "common:licenseType": "Free of charge for all users and uses"
      }
    }
  }
}
```

### 2.4 Minimal `evidence/registry.json`

```json
{
  "schema": "lci-ws.evidence-registry.v1",
  "entries": [
    {
      "doc_id": "DOC-EXAMPLE-001",
      "title": "Widget Workshop Manual (2025)",
      "file": "evidence/files/widget-workshop-manual-2025.pdf",
      "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "bytes": 12480,
      "url": "https://example.invalid/manuals/widget-workshop-manual-2025.pdf",
      "citation": "page",
      "registered_at_utc": "2026-01-15T00:00:00Z"
    }
  ]
}
```

### 2.5 Minimal `submission_manifest.json`

```json
{
  "schema": "lci-bench.submission-manifest.v2",
  "targets": [
    {
      "target_id": "TGT-EXAMPLE-01",
      "action": "supply",
      "reason": "Constructed mechanical widget polishing process and product flow grounded in Workshop Manual Table 2.",
      "limitations": [
        "Bench-scale manual polishing only; excludes automated shop fixtures."
      ],
      "entity_keys": [
        "process/11111111-2222-4333-8444-555555555501@01.01.000",
        "flow/11111111-2222-4333-8444-555555555502@01.01.000",
        "source/11111111-2222-4333-8444-555555555504@01.01.000"
      ],
      "evidence_anchors": [
        { "doc_id": "DOC-EXAMPLE-001", "page": 4 }
      ],
      "quantities": {
        "reference_output": { "value": 1.0, "unit": "Item(s)" },
        "unpolished_widget_input": { "value": 1.0, "unit": "Item(s)" }
      }
    }
  ],
  "exchange_anchors": [
    {
      "process_key": "process/11111111-2222-4333-8444-555555555501@01.01.000",
      "exchange_id": "0",
      "source_uuid": "11111111-2222-4333-8444-555555555504",
      "source_version": "01.01.000",
      "source_relpath": "evidence/files/widget-workshop-manual-2025.pdf",
      "source_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    },
    {
      "process_key": "process/11111111-2222-4333-8444-555555555501@01.01.000",
      "exchange_id": "1",
      "source_uuid": "11111111-2222-4333-8444-555555555504",
      "source_version": "01.01.000",
      "source_relpath": "evidence/files/widget-workshop-manual-2025.pdf",
      "source_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    }
  ]
}
```

### 2.6 Minimal `handoff.json`

```json
{
  "request_digest": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "summary": "Delivered local candidate process, product flow, and source for mechanical widget polishing.",
  "status": "ready",
  "no_change": false,
  "friction": [],
  "search_evidence": [
    {
      "source": "Example Guild Public Library",
      "query": "mechanical widget polishing inventory table",
      "outcome": "Retrieved Widget Workshop Manual (2025), Table 2 on page 4."
    }
  ]
}
```

See also: [DATABASE_OBJECTS_AND_FIELDS.md](DATABASE_OBJECTS_AND_FIELDS.md) and [WORKSPACE_CLI_AND_FORMAT.md](WORKSPACE_CLI_AND_FORMAT.md).
