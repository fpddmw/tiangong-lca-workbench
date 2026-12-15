# TIDAS / ILCD Database Objects and Fields

This document is a concise, neutral data-format reference for the local TIDAS / ILCD JSON database (`db/` and `staging/`). Authoritative field-level constraints live in the JSON Schema files under `schemas/tidas/`.

---

## 1. Object Kinds, Categories, and Mutability

| `kind` | Directory (`category`) | JSON Root Key | Info Section Key | Reference `@type` | Mutability |
|---|---|---|---|---|---|
| `process` | `processes` | `processDataSet` | `processInformation` | `"process data set"` | Writable |
| `flow` | `flows` | `flowDataSet` | `flowInformation` | `"flow data set"` | Writable |
| `source` | `sources` | `sourceDataSet` | `sourceInformation` | `"source data set"` | Writable |
| `lifecyclemodel` | `lifecyclemodels` | `lifeCycleModelDataSet` | `lifeCycleModelInformation` | `"life cycle model data set"` | Writable |
| `contact` | `contacts` | `contactDataSet` | `contactInformation` | `"contact data set"` | Writable |
| `unitgroup` | `unitgroups` | `unitGroupDataSet` | `unitGroupInformation` | `"unit group data set"` | **Read-only** |
| `flowproperty` | `flowproperties` | `flowPropertyDataSet` | `flowPropertiesInformation` | `"flow property data set"` | **Read-only** |
| `lciamethod` | `lciamethods` | `LCIAMethodDataSet` | `LCIAMethodInformation` | `"LCIA method data set"` | **Read-only** |

### Read-Only Reference Categories
`unitgroups`, `flowproperties`, and `lciamethods` are **read-only reference categories** supplied by the frozen snapshot. Do not stage new or modified files in these categories. Query available records with `.venv/bin/lci-ws db list --kind unitgroup` or `--kind flowproperty` and cite their exact UUID and version.

---

## 2. Canonical Identity, Versioning, and File Layout

- **Canonical entity key**: `<kind>/<uuid>@<XX.XX.XXX>`
  - `<kind>` is lowercase (e.g., `process`, `flow`, `source`, `lifecyclemodel`, `contact`, `unitgroup`, `flowproperty`).
  - `<uuid>` is a lowercase RFC 4122 UUID (`8-4-4-4-12` hex).
  - `<XX.XX.XXX>` is a three-segment zero-padded version (e.g., `01.01.000`).
- **Staged file path**: `staging/<category>/<uuid>_<version>.json` (written automatically by `.venv/bin/lci-ws stage --input <FILE>`).
- **Immutability of committed versions**: An existing `(kind, uuid, version)` in `db/` is immutable. When revising an existing dataset, retain its UUID, assign a strictly higher version (e.g., `01.01.001`), and record the predecessor under `administrativeInformation.publicationAndOwnership.common:referenceToPrecedingDataSetVersion`.
- **No platform fields**: Account/platform metadata (`owner`, `stateCode`, `state_code`, `user_id`, `created_by`, `updated_by`) is outside the neutral TIDAS dataset payload and is stripped when staging.
- **Localized strings**: Multilingual fields use arrays of language-tagged objects:
  ```json
  [
    { "@xml:lang": "en", "#text": "English text" },
    { "@xml:lang": "zh", "#text": "中文文本" }
  ]
  ```
  Do not repeat the same `@xml:lang` code inside the same array.

---

## 3. Required Top-Level Sections and Key Fields

Every dataset carries standard ILCD XML-JSON root attributes (`@xmlns`, `@xmlns:common`, `@xmlns:xsi`, `@version` `"1.1"`, `@xsi:schemaLocation`, plus `@locations` on `process`, `flow`, and `lifecyclemodel`, and `@xmlns:ecn` on `flow`; see `schemas/tidas/` for exact schema requirements), its `<infoSection>`, and `administrativeInformation`.

### Common Identity & Administrative Fields (All Kinds)
- `<infoSection>.dataSetInformation.common:UUID`: dataset UUID (must match filename and canonical key).
- `administrativeInformation.dataEntryBy.common:timeStamp`: ISO-8601 UTC timestamp (e.g., `"2026-01-15T00:00:00Z"`).
- `administrativeInformation.dataEntryBy.common:referenceToDataSetFormat`: reference to the ILCD format `source data set` in `db/`.
- `administrativeInformation.publicationAndOwnership.common:dataSetVersion`: version `XX.XX.XXX`.
- `administrativeInformation.publicationAndOwnership.common:referenceToOwnershipOfDataSet`: reference to owner `contact data set` (when present in `db/`).

### `process` (`processDataSet`)
Required top-level sections: `processInformation`, `modellingAndValidation`, `administrativeInformation`, `exchanges`.
- `processInformation`:
  - `dataSetInformation`: `common:UUID`, `name` (`baseName`, `treatmentStandardsRoutes`, `mixAndLocationTypes`, optional `functionalUnitFlowProperties`), `classificationInformation`, `common:generalComment`.
  - `quantitativeReference`: `@type` (e.g., `"Reference flow(s)"`) and `referenceToReferenceFlow` matching the `@dataSetInternalID` of the reference exchange(s) in `exchanges.exchange`.
  - `time`: `common:referenceYear`, optional `common:dataSetValidUntil`.
  - `geography`: `locationOfOperationSupplyOrProduction.@location` (geography/region code).
  - `technology`: `technologyDescriptionAndIncludedProcesses` (required by TIDAS schema).
- `modellingAndValidation`: `LCIMethodAndAllocation`, `dataSourcesTreatmentAndRepresentativeness` (including `dataCutOffAndCompletenessPrinciples`, `referenceToDataSource`, and `annualSupplyOrProductionVolume`), `completeness`, `validation.review`, `complianceDeclarations.compliance`.
- `exchanges.exchange[]`: list (or single object) of exchange rows; key fields on each exchange:
  - `@dataSetInternalID`: unique integer/string identifier within the process (`"0"`, `"1"`, ...).
  - `exchangeDirection`: `"Input"` or `"Output"`.
  - `referenceToFlowDataSet`: exact cross-object reference to a `flow data set`.
  - `meanAmount` and `resultingAmount`: finite numeric strings (keep equal when no parameter/variable alters the value).
  - `unit`: optional explicit unit string (TIDAS normally derives the unit from the referenced flow's `flowproperty` -> `unitgroup` chain; whenever `unit` is declared explicitly, it must match the flow's unit dimension).
  - `dataDerivationTypeStatus`: one of `"Measured"`, `"Calculated"`, `"Estimated"`, `"Unknown derivation"`, `"Missing important"`, `"Missing unimportant"`.
  - `referencesToDataSource.referenceToDataSource`: exact `source data set` reference(s) grounding the exchange.
  - `generalComment`: optional localized note for derivation or provenance details.
- `allocations` (optional, on exchanges of multi-output processes):
  - Container `allocations.allocation` (object or array of objects), each entry having:
    - `@internalReferenceToCoProduct`: `@dataSetInternalID` of the corresponding co-product output exchange in the same process.
    - `@allocatedFraction`: numeric percentage string in `[0, 100]`.
  - For any exchange carrying `allocations`, the sum of `@allocatedFraction` across co-products must equal `100`.
- `administrativeInformation`: `common:commissionerAndGoal`, `dataEntryBy`, `publicationAndOwnership` (including `common:dataSetVersion`, `common:permanentDataSetURI`, `common:copyright`, `common:licenseType`).

### `flow` (`flowDataSet`)
Required top-level sections: `flowInformation`, `modellingAndValidation`, `administrativeInformation`, `flowProperties`.
- `flowInformation`:
  - `dataSetInformation`: `common:UUID`, `name` (`baseName`, plus `treatmentStandardsRoutes` and `mixAndLocationTypes` for product/waste flows, and optional `flowProperties`), `classificationInformation` (`common:classification` for product/waste flows or `common:elementaryFlowCategorization` for elementary flows), optional `CASNumber`, `common:generalComment`.
  - `quantitativeReference`: `referenceToReferenceFlowProperty` matching `@dataSetInternalID` of the reference entry in `flowProperties.flowProperty`.
- `modellingAndValidation`: `LCIMethod.typeOfDataSet` (`"Product flow"`, `"Elementary flow"`, `"Waste flow"`, or `"Other flow"`), `complianceDeclarations.compliance`.
- `flowProperties.flowProperty[]`: list (or single object) with `@dataSetInternalID`, `referenceToFlowPropertyDataSet` (exact `flow property data set` reference), and `meanValue` (typically `"1"` for the reference property).
- `administrativeInformation`: `dataEntryBy`, `publicationAndOwnership`.

### `source` (`sourceDataSet`)
Required top-level sections: `sourceInformation`, `administrativeInformation`.
- `sourceInformation.dataSetInformation`: `common:UUID`, `common:shortName`, `classificationInformation`, `sourceCitation`, `publicationType`, `sourceDescriptionOrComment`, optional `referenceToDigitalFile` (`@uri`), `referenceToContact`.
- `administrativeInformation`: `dataEntryBy`, `publicationAndOwnership`.

### `lifecyclemodel` (`lifeCycleModelDataSet`)
Required top-level sections: `lifeCycleModelInformation`, `modellingAndValidation`, `administrativeInformation`.
- `lifeCycleModelInformation`:
  - `dataSetInformation`: `common:UUID`, `name`, `classificationInformation`, optional `referenceToResultingProcess`.
  - `quantitativeReference`: `referenceToReferenceProcess` matching `@dataSetInternalID` of a `processInstance`.
  - `technology.processes.processInstance[]`: `@dataSetInternalID`, `referenceToProcess` (exact `process data set` reference), `@multiplicationFactor` (or `scalingFactor`), and `connections.outputExchange[]` linking output flow (`@flowUUID`, `@version`) to `downstreamProcess[]` (`@id`, input flow).
- `modellingAndValidation`: `validation`, `complianceDeclarations`.
- `administrativeInformation`: `common:commissionerAndGoal`, `dataEntryBy`, `publicationAndOwnership`.

### `contact` (`contactDataSet`)
Required top-level sections: `contactInformation`, `administrativeInformation`.
- `contactInformation.dataSetInformation`: `common:UUID`, `common:shortName`, `common:name`, `classificationInformation`, optional `contactAddress`, `WWWAddress`, `contactDescriptionOrComment`.
- `administrativeInformation`: `dataEntryBy`, `publicationAndOwnership`.

### Read-Only Reference Structures (`unitgroup`, `flowproperty`)
- `unitGroupDataSet`: `unitGroupInformation.dataSetInformation`, `unitGroupInformation.quantitativeReference.referenceToReferenceUnit`, `units.unit[]` (`@dataSetInternalID`, `name`, `meanValue`), `administrativeInformation`.
- `flowPropertyDataSet`: `flowPropertiesInformation.dataSetInformation`, `flowPropertiesInformation.quantitativeReference.referenceToReferenceUnitGroup` (links to a `unit group data set`), `administrativeInformation`.

---

## 4. Cross-Object Reference Structure and Unit Chain

Every cross-object pointer uses the standard ILCD reference object shape:

```json
{
  "@type": "flow data set",
  "@refObjectId": "11111111-2222-4333-8444-555555555502",
  "@version": "01.01.000",
  "@uri": "../flows/11111111-2222-4333-8444-555555555502_01.01.000.xml",
  "common:shortDescription": [
    { "@xml:lang": "en", "#text": "Short label of referenced object" }
  ]
}
```

- `@type`, `@refObjectId`, and `@version` together define the exact target key `<kind>/<uuid>@<version>`, which must exist in `db/` or `staging/`.
- When `@uri` is provided, its category, UUID, and version must match `@type`, `@refObjectId`, and `@version` without conflict.
- **Unit resolution chain**: A process exchange references a `flow`, whose `quantitativeReference.referenceToReferenceFlowProperty` selects an entry in `flowProperties.flowProperty[]`, which references a `flowproperty`, which references a `unitgroup`, which defines the reference unit (`units.unit[]`). Exchange units must stay dimensionally consistent with this chain.

See also: [WORKSPACE_CLI_AND_FORMAT.md](WORKSPACE_CLI_AND_FORMAT.md) and [SUBMISSION_CONTRACT_AND_EXAMPLE.md](SUBMISSION_CONTRACT_AND_EXAMPLE.md).
