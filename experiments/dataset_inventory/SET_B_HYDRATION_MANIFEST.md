# Set B Source Resolution & Open-Access Hydration Manifest (`P1-17`)

> **License & Anti-Bot Compliance**: Strictly zero CAPTCHA/paywall circumvention. Only genuine Open-Access / public PDFs verified with `%PDF-` magic bytes and `pypdf` page count are stored under `experiments/_hydrated_sources/pdfs/` with `[Page N]` Markdown in `experiments/_hydrated_sources/parsed/`. Copyright-restricted or non-OA DOIs record verified Crossref bibliographic metadata + local hydration recipes. All PII, handles, account UUIDs, Feishu URLs/tokens, and `<HOME>` paths are stripped.

## 1. Global Resolution Summary (`12` Set B Packages)

- **Locally Matched & Verified Primary Docs**: `48` (`0` corrupted/LFS excluded)
- **Demand Cards with URL/DOI Citations**: `177` (`115` across `EP-08/14/15/16/17` + `48` across `PKG-PV/STEEL/TEXTILE` + `EP-29-30-GOV` governance refs)
- **Unique External URLs / DOIs Resolved**: `166`
  - `hydrated_oa_pdf`: `27` (valid `%PDF-` + `[Page N]` Markdown extracted)
  - `doi_metadata_verified_local_hydration_recipe`: `6`
  - `public_web_html_reference`: `89`
  - `unreachable_or_restricted_ref`: `44`

## 2. Per-Package Summary Table

| Episode / Package | Double-Clean | Targets | Local Valid PDFs | Demands w/ URL/DOI | Unique Ext Refs | Hydrated OA PDFs | DOI Recipes | Public HTML Refs | Unreachable/Restricted |
| --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `EP-14` | Yes | 6 | 9 | 10 | 9 | 0 | 0 | 6 | 3 |
| `EP-15` | Yes | 6 | 12 | 16 | 16 | 4 | 0 | 11 | 1 |
| `EP-16` | Yes | 6 | 13 | 9 | 9 | 0 | 2 | 6 | 1 |
| `EP-17` | Yes | 6 | 3 | 37 | 35 | 5 | 2 | 16 | 12 |
| `PKG-PV-FLUORO-SILICON` | Yes | 6 | 0 | 19 | 20 | 4 | 1 | 11 | 4 |
| `PKG-STEEL-METALLURGY` | Yes | 6 | 0 | 17 | 15 | 2 | 1 | 5 | 7 |
| `PKG-TEXTILE-02` | Yes | 6 | 0 | 12 | 11 | 3 | 0 | 5 | 3 |
| `EP-24` | Yes | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `EP-28` | Yes | 5 | 10 | 0 | 0 | 0 | 0 | 0 | 0 |
| `EP-08` | Comp. | 7 | 1 | 43 | 40 | 7 | 0 | 22 | 11 |
| `EP-23R` | Comp. | 5 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `EP-29-30-GOV` | Comp. | 6 | 0 | 14 | 13 | 3 | 0 | 7 | 3 |

## 3. Newly Hydrated Open-Access PDFs (`experiments/_hydrated_sources/`)

| Ref ID | Packages | Pages | SHA-256 (prefix) | PDF Path | Parsed Markdown |
| --- | --- | ---: | --- | --- | --- |
| `SETB-REF-002` | EP-08 | 33 | `1a17e882238a` | `experiments/_hydrated_sources/pdfs/SETB-REF-002_1a17e882238a.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-002_1a17e882238a.md` |
| `SETB-REF-005` | EP-15 | 10 | `e5e9ddc09cc6` | `experiments/_hydrated_sources/pdfs/SETB-REF-005_e5e9ddc09cc6.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-005_e5e9ddc09cc6.md` |
| `SETB-REF-010` | PKG-TEXTILE-02 | 18 | `9110fed4ca59` | `experiments/_hydrated_sources/pdfs/SETB-REF-010_9110fed4ca59.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-010_9110fed4ca59.md` |
| `SETB-REF-012` | EP-29-30-GOV | 31 | `0fd80db94642` | `experiments/_hydrated_sources/pdfs/SETB-REF-012_0fd80db94642.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-012_0fd80db94642.md` |
| `SETB-REF-027` | EP-08 | 344 | `58d803cba999` | `experiments/_hydrated_sources/pdfs/SETB-REF-027_58d803cba999.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-027_58d803cba999.md` |
| `SETB-REF-029` | EP-15 | 15 | `5a1cec961a27` | `experiments/_hydrated_sources/pdfs/SETB-REF-029_5a1cec961a27.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-029_5a1cec961a27.md` |
| `SETB-REF-089` | PKG-PV-FLUORO-SILICON | 14 | `5de2dc0798c3` | `experiments/_hydrated_sources/pdfs/SETB-REF-089_5de2dc0798c3.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-089_5de2dc0798c3.md` |
| `SETB-REF-090` | PKG-STEEL-METALLURGY | 161 | `ff97c56a09ae` | `experiments/_hydrated_sources/pdfs/SETB-REF-090_ff97c56a09ae.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-090_ff97c56a09ae.md` |
| `SETB-REF-091` | EP-08 | 2 | `e7133abaecee` | `experiments/_hydrated_sources/pdfs/SETB-REF-091_e7133abaecee.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-091_e7133abaecee.md` |
| `SETB-REF-092` | EP-17 | 226 | `595e6e666742` | `experiments/_hydrated_sources/pdfs/SETB-REF-092_595e6e666742.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-092_595e6e666742.md` |
| `SETB-REF-106` | PKG-PV-FLUORO-SILICON, PKG-TEXTILE-02 | 618 | `f5a10be7b476` | `experiments/_hydrated_sources/pdfs/SETB-REF-106_f5a10be7b476.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-106_f5a10be7b476.md` |
| `SETB-REF-118` | PKG-TEXTILE-02 | 22 | `b14e3c807471` | `experiments/_hydrated_sources/pdfs/SETB-REF-118_b14e3c807471.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-118_b14e3c807471.md` |
| `SETB-REF-121` | EP-29-30-GOV | 4 | `dadd245e9cfe` | `experiments/_hydrated_sources/pdfs/SETB-REF-121_dadd245e9cfe.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-121_dadd245e9cfe.md` |
| `SETB-REF-122` | EP-08 | 9 | `db5b86531656` | `experiments/_hydrated_sources/pdfs/SETB-REF-122_db5b86531656.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-122_db5b86531656.md` |
| `SETB-REF-123` | EP-08 | 6 | `e493d3232259` | `experiments/_hydrated_sources/pdfs/SETB-REF-123_e493d3232259.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-123_e493d3232259.md` |
| `SETB-REF-124` | EP-17 | 4 | `14f4b35ffc9a` | `experiments/_hydrated_sources/pdfs/SETB-REF-124_14f4b35ffc9a.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-124_14f4b35ffc9a.md` |
| `SETB-REF-125` | PKG-PV-FLUORO-SILICON | 5 | `9c1c60de3a5f` | `experiments/_hydrated_sources/pdfs/SETB-REF-125_9c1c60de3a5f.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-125_9c1c60de3a5f.md` |
| `SETB-REF-126` | EP-08 | 89 | `8c679a3e4603` | `experiments/_hydrated_sources/pdfs/SETB-REF-126_8c679a3e4603.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-126_8c679a3e4603.md` |
| `SETB-REF-127` | EP-15 | 29 | `6e151b10a970` | `experiments/_hydrated_sources/pdfs/SETB-REF-127_6e151b10a970.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-127_6e151b10a970.md` |
| `SETB-REF-128` | EP-17 | 9 | `0fb9add1c22e` | `experiments/_hydrated_sources/pdfs/SETB-REF-128_0fb9add1c22e.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-128_0fb9add1c22e.md` |
| `SETB-REF-129` | EP-17 | 9 | `0fb9add1c22e` | `experiments/_hydrated_sources/pdfs/SETB-REF-129_0fb9add1c22e.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-129_0fb9add1c22e.md` |
| `SETB-REF-130` | PKG-STEEL-METALLURGY | 20 | `6713e316dc1d` | `experiments/_hydrated_sources/pdfs/SETB-REF-130_6713e316dc1d.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-130_6713e316dc1d.md` |
| `SETB-REF-132` | EP-17 | 126 | `81c5fb34b6bc` | `experiments/_hydrated_sources/pdfs/SETB-REF-132_81c5fb34b6bc.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-132_81c5fb34b6bc.md` |
| `SETB-REF-133` | EP-15 | 71 | `cf5918380244` | `experiments/_hydrated_sources/pdfs/SETB-REF-133_cf5918380244.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-133_cf5918380244.md` |
| `SETB-REF-135` | EP-29-30-GOV | 109 | `cbf19f2ea449` | `experiments/_hydrated_sources/pdfs/SETB-REF-135_cbf19f2ea449.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-135_cbf19f2ea449.md` |
| `SETB-REF-150` | EP-08 | 598 | `eb946226d9ba` | `experiments/_hydrated_sources/pdfs/SETB-REF-150_eb946226d9ba.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-150_eb946226d9ba.md` |
| `SETB-REF-151` | PKG-PV-FLUORO-SILICON | 48 | `7739851a4555` | `experiments/_hydrated_sources/pdfs/SETB-REF-151_7739851a4555.pdf` | `experiments/_hydrated_sources/parsed/SETB-REF-151_7739851a4555.md` |

## 4. Copyright-Restricted / Non-OA DOI Hydration Recipes

| Ref ID | DOI | Packages | Publisher | Title (Crossref Verified) | Local Hydration Recipe |
| --- | --- | --- | --- | --- | --- |
| `SETB-REF-001` | `10.1016/j.hydromet.2026.106661` | EP-16 | Elsevier BV | Impurity control and post-crystallization purification of CoSO4•7H2O for battery | Resolve DOI `10.1016/j.hydromet.2026.106661` via institutional/licensed access or Unpaywall OA mirror; verify PDF magic bytes `%PDF-` and run `[Page N]` extraction. |
| `SETB-REF-003` | `10.1039/d5gc04123f` | EP-16 | Royal Society of Chemistry (RSC) | A green chemical protocol for the separation of spent LiFePO <sub>4</sub> cathod | Resolve DOI `10.1039/d5gc04123f` via institutional/licensed access or Unpaywall OA mirror; verify PDF magic bytes `%PDF-` and run `[Page N]` extraction. |
| `SETB-REF-004` | `10.1080/21870764.2023.2220237` | PKG-PV-FLUORO-SILICON | Informa UK Limited | Synthesis of spherical-like β-Si<sub>3</sub>N<sub>4</sub> powder by direct nitri | Resolve DOI `10.1080/21870764.2023.2220237` via institutional/licensed access or Unpaywall OA mirror; verify PDF magic bytes `%PDF-` and run `[Page N]` extraction. |
| `SETB-REF-007` | `10.2903/j.efsa.2018.5450` | EP-17 | Wiley | Safety of the food enzyme glucoamylase from a genetically modified Aspergillus n | Resolve DOI `10.2903/j.efsa.2018.5450` via institutional/licensed access or Unpaywall OA mirror; verify PDF magic bytes `%PDF-` and run `[Page N]` extraction. |
| `SETB-REF-008` | `10.2903/j.efsa.2024.9081` | EP-17 | Wiley | Safety evaluation of the food enzyme α‐amylase from the non‐genetically modified | Resolve DOI `10.2903/j.efsa.2024.9081` via institutional/licensed access or Unpaywall OA mirror; verify PDF magic bytes `%PDF-` and run `[Page N]` extraction. |
| `SETB-REF-009` | `10.3390/met16101157` | PKG-STEEL-METALLURGY | MDPI AG | Low-Carbon Ferrochrome Production by Mixing Ore–Lime Melt and Ferrosilicochrome: | Resolve DOI `10.3390/met16101157` via institutional/licensed access or Unpaywall OA mirror; verify PDF magic bytes `%PDF-` and run `[Page N]` extraction. |
