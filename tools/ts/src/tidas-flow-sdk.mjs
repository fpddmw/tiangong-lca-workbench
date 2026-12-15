#!/usr/bin/env node
/**
 * Unified @tiangong-lca/tidas-sdk adapter for Flow build, update-normalization, and SDK validation.
 *
 * Uses the exact @tiangong-lca/tidas-sdk bundled with the selected @tiangong-lca/cli entry.
 */
import { randomUUID } from "node:crypto";
import { readFileSync, realpathSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const STANDARD_FLOW_PROPERTIES = {
  kg: {
    uuid: "93a60a56-a3c8-11da-a746-0800200b9a66",
    version: "03.00.003",
    zh: "质量",
    en: "Mass",
  },
  m3: {
    uuid: "93a60a56-a3c8-22da-a746-0800200c9a66",
    version: "03.00.003",
    zh: "体积",
    en: "Volume",
  },
  MJ: {
    uuid: "93a60a56-a3c8-11da-a746-0800200c9a66",
    version: "03.00.003",
    zh: "净热值",
    en: "Net calorific value",
  },
  "MJ_GCV": {
    uuid: "93a60a56-a3c8-14da-a746-0800200c9a66",
    version: "03.00.003",
    zh: "总热值",
    en: "Gross calorific value",
  },
  m2: {
    uuid: "93a60a56-a3c8-19da-a746-0800200c9a66",
    version: "03.00.003",
    zh: "面积",
    en: "Area",
  },
  "m2*a": {
    uuid: "93a60a56-a3c8-21da-a746-0800200c9a66",
    version: "03.00.003",
    zh: "面积乘以时间",
    en: "Area * time",
  },
  "Item(s)": {
    uuid: "01846770-4cfe-4a25-8ad9-919d8d378345",
    version: "03.00.004",
    zh: "物品数量",
    en: "Number of items",
  },
  "t*km": {
    uuid: "838aaa20-0117-11db-92e3-0800200c9a66",
    version: "03.00.000",
    zh: "货物运输（质量×距离）",
    en: "Goods transport (mass*distance)",
  },
  m: {
    uuid: "838aaa23-0117-11db-92e3-0800200c9a66",
    version: "03.00.000",
    zh: "长度",
    en: "Length",
  },
  kBq: {
    uuid: "93a60a56-a3c8-17da-a746-0800200c9a66",
    version: "03.00.003",
    zh: "放射性",
    en: "Radioactivity",
  },
};

const KNOWN_FP_BY_UUID = Object.fromEntries(
  Object.values(STANDARD_FLOW_PROPERTIES).map((entry) => [entry.uuid.toLowerCase(), entry])
);

const DEFAULT_CONTACT = {
  "@type": "contact data set",
  "@refObjectId": "f4b4c314-8c4c-4c83-968f-5b3c7724f6a8",
  "@version": "01.00.001",
  "@uri": "../contacts/f4b4c314-8c4c-4c83-968f-5b3c7724f6a8_01.00.001.xml",
  "common:shortDescription": [
    { "@xml:lang": "zh", "#text": "天工LCA数据团队" },
    { "@xml:lang": "en", "#text": "Tiangong LCA Data Working Group" },
  ],
};

const DEFAULT_FORMAT_SOURCE = {
  "@type": "source data set",
  "@refObjectId": "a97a0155-0234-4b87-b4ce-a45da52f2a40",
  "@version": "03.00.003",
  "@uri": "../sources/a97a0155-0234-4b87-b4ce-a45da52f2a40_03.00.003.xml",
  "common:shortDescription": [
    { "@xml:lang": "en", "#text": "ILCD format" },
    { "@xml:lang": "zh", "#text": "ILCD 数据格式" },
  ],
};

const DEFAULT_COMPLIANCE_SOURCE = {
  "@type": "source data set",
  "@refObjectId": "d92a1a12-2545-49e2-a585-55c259997756",
  "@version": "20.20.002",
  "@uri": "../sources/d92a1a12-2545-49e2-a585-55c259997756_20.20.002.xml",
  "common:shortDescription": [
    { "@xml:lang": "zh", "#text": "ILCD 数据网络入门级合规系统" },
    { "@xml:lang": "en", "#text": "ILCD Data Network - Entry-level" },
  ],
};

function parseArgs(argv) {
  const args = [];
  let cliEntry = "";
  let useStdin = false;
  for (let i = 0; i < argv.length; i += 1) {
    const token = argv[i];
    if (token === "--cli-entry" && i + 1 < argv.length) {
      cliEntry = argv[i + 1];
      i += 1;
    } else if (token.startsWith("--cli-entry=")) {
      cliEntry = token.split("=", 2)[1];
    } else if (token === "--stdin") {
      useStdin = true;
    } else {
      args.push(token);
    }
  }
  if (!cliEntry) {
    throw new Error("--cli-entry <path-to-tiangong-lca.js> is required.");
  }
  const subcommand = args[0] ?? "";
  return { cliEntry, subcommand, rest: args.slice(1), useStdin };
}

function loadSdk(cliEntry) {
  const req = createRequire(realpathSync(cliEntry));
  const sdkEntry = req.resolve("@tiangong-lca/tidas-sdk");
  const sdk = req("@tiangong-lca/tidas-sdk");
  let dir = dirname(sdkEntry);
  let sdkRoot = dir;
  while (dir && dir !== dirname(dir)) {
    try {
      const pkg = JSON.parse(readFileSync(join(dir, "package.json"), "utf8"));
      if (pkg.name === "@tiangong-lca/tidas-sdk") {
        sdkRoot = dir;
        break;
      }
    } catch {
      // walk up
    }
    dir = dirname(dir);
  }
  return { sdk, sdkRoot };
}

function loadCpcCatalog(sdk, sdkRoot) {
  let raw = null;
  if (typeof sdk.getTidasSchemaData === "function") {
    try {
      raw = sdk.getTidasSchemaData("flows_product_category");
    } catch {
      raw = null;
    }
  }
  if (!raw) {
    const schemaPath = join(
      sdkRoot,
      "dist",
      "runtime-assets",
      "tidas",
      "schemas",
      "tidas_flows_product_category.json"
    );
    raw = JSON.parse(readFileSync(schemaPath, "utf8"));
  }
  const byId = new Map();
  for (const item of raw?.oneOf ?? []) {
    const props = item?.properties;
    const level = props?.["@level"]?.const;
    const classId = props?.["@classId"]?.const;
    const text = props?.["#text"]?.const;
    if (level !== undefined && classId && text) {
      byId.set(String(classId), {
        "@level": String(level),
        "@classId": String(classId),
        "#text": String(text),
      });
    }
  }
  return byId;
}

function buildCpcChain(cpcCode, cpcMap) {
  const code = String(cpcCode ?? "").trim();
  if (!code) {
    throw new Error("cpc_code must not be empty.");
  }
  if (!cpcMap.has(code)) {
    throw new Error(`Unknown CPC code '${code}' in @tiangong-lca/tidas-sdk product category schema.`);
  }
  const classes = [];
  for (let i = 1; i <= code.length; i += 1) {
    const prefix = code.slice(0, i);
    const entry = cpcMap.get(prefix);
    if (!entry) {
      throw new Error(`Missing CPC parent '${prefix}' for '${code}'.`);
    }
    classes.push({ ...entry });
  }
  return classes;
}

function localized(zh, en) {
  const z = String(zh ?? "").trim();
  const e = String(en ?? "").trim();
  if (!z || !e) {
    throw new Error(`Both 'zh' and 'en' non-empty strings are required (got zh=${JSON.stringify(z)}, en=${JSON.stringify(e)}).`);
  }
  return [
    { "@xml:lang": "zh", "#text": z },
    { "@xml:lang": "en", "#text": e },
  ];
}

function normalizeLangListInput(val, label) {
  if (Array.isArray(val)) {
    return structuredClone(val);
  }
  if (val && typeof val === "object") {
    return localized(val.zh, val.en);
  }
  throw new Error(`Invalid bilingual input for ${label}; expected {zh, en} or localized entry list.`);
}

function nowUtcIso() {
  return new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
}

function permanentFlowUri(uuid, version) {
  return `https://lcdn.tiangong.earth/datasetdetail/flow.xhtml?uuid=${uuid}&version=${version}`;
}

function makeFlowPropertyEntry(spec, index) {
  const iid = String(spec.internal_id ?? index);
  const meanVal = spec.mean_value !== undefined ? String(spec.mean_value) : index === 0 ? "1.0" : "";
  if (!meanVal) {
    throw new Error(`Flow property at index ${index} requires mean_value.`);
  }
  let fpMeta = null;
  if (spec.unit && Object.hasOwn(STANDARD_FLOW_PROPERTIES, spec.unit)) {
    fpMeta = STANDARD_FLOW_PROPERTIES[spec.unit];
  } else if (spec.fp_uuid) {
    const fpKey = String(spec.fp_uuid).toLowerCase();
    const known = Object.hasOwn(KNOWN_FP_BY_UUID, fpKey) ? KNOWN_FP_BY_UUID[fpKey] : null;
    fpMeta = {
      uuid: String(spec.fp_uuid).toLowerCase(),
      version: String(spec.fp_version || known?.version || "03.00.003"),
      zh: String(spec.short_desc_zh || known?.zh || ""),
      en: String(spec.short_desc_en || known?.en || ""),
    };
  }
  if (!fpMeta || !fpMeta.uuid || !fpMeta.zh || !fpMeta.en) {
    throw new Error(`Flow property at index ${index} requires known unit or explicit fp_uuid/fp_version/short_desc_zh/short_desc_en.`);
  }
  const entry = {
    "@dataSetInternalID": iid,
    meanValue: meanVal,
    referenceToFlowPropertyDataSet: {
      "@type": "flow property data set",
      "@refObjectId": fpMeta.uuid,
      "@version": fpMeta.version,
      "@uri": `../flowproperties/${fpMeta.uuid}_${fpMeta.version}.xml`,
      "common:shortDescription": localized(fpMeta.zh, fpMeta.en),
    },
  };
  if (spec.data_derivation) {
    entry.dataDerivationTypeStatus = String(spec.data_derivation);
  }
  if (spec.comment_zh || spec.comment_en) {
    entry.generalComment = localized(spec.comment_zh, spec.comment_en);
  }
  return entry;
}

function sanitizeFlowDocument(doc) {
  const cloned = structuredClone(doc);
  const fds = cloned?.flowDataSet;
  if (!fds || typeof fds !== "object") {
    return cloned;
  }
  // Ensure full FlowSchema root attributes (TidasFlow.initializeDefaults omits @xmlns:ecn and @locations)
  fds["@xmlns"] = "http://lca.jrc.it/ILCD/Flow";
  fds["@xmlns:common"] = "http://lca.jrc.it/ILCD/Common";
  fds["@xmlns:ecn"] = "http://eplca.jrc.ec.europa.eu/ILCD/Extensions/2018/ECNumber";
  fds["@xmlns:xsi"] = "http://www.w3.org/2001/XMLSchema-instance";
  fds["@version"] = "1.1";
  fds["@locations"] = "../ILCDLocations.xml";
  fds["@xsi:schemaLocation"] = "http://lca.jrc.it/ILCD/Flow ../../schemas/ILCD_FlowDataSet.xsd";

  const fi = fds.flowInformation;
  if (fi && typeof fi === "object") {
    const dsi = fi.dataSetInformation;
    if (dsi && typeof dsi === "object") {
      // Strip extraneous non-Flow keys injected by TidasFlow.initializeDefaults()
      delete dsi["common:name"];
      delete dsi["common:shortName"];
      if (Array.isArray(dsi["common:synonyms"]) && dsi["common:synonyms"].length === 0) {
        delete dsi["common:synonyms"];
      }
      if (Array.isArray(dsi["common:generalComment"]) && dsi["common:generalComment"].length === 0) {
        delete dsi["common:generalComment"];
      }
      const nameObj = dsi.name;
      if (nameObj && typeof nameObj === "object") {
        for (const key of ["baseName", "treatmentStandardsRoutes", "mixAndLocationTypes", "flowProperties"]) {
          if (Array.isArray(nameObj[key]) && nameObj[key].length === 0) {
            delete nameObj[key];
          }
        }
      }
      const cc = dsi.classificationInformation?.["common:classification"];
      if (cc && typeof cc === "object" && !Array.isArray(cc)) {
        if (cc["common:other"]?.["tidasimport:conversionGap"]) {
          const other = { ...cc["common:other"] };
          delete other["tidasimport:conversionGap"];
          if (Object.keys(other).length === 0) {
            delete cc["common:other"];
          } else {
            cc["common:other"] = other;
          }
        }
      }
    }
    // geography.locationOfSupply is optional: omit empty geography: {}
    if (
      fi.geography &&
      typeof fi.geography === "object" &&
      (fi.geography.locationOfSupply === undefined ||
        fi.geography.locationOfSupply === null ||
        fi.geography.locationOfSupply === "" ||
        (Array.isArray(fi.geography.locationOfSupply) && fi.geography.locationOfSupply.length === 0))
    ) {
      const geoKeys = Object.keys(fi.geography).filter((k) => k !== "locationOfSupply");
      if (geoKeys.length === 0) {
        delete fi.geography;
      } else {
        delete fi.geography.locationOfSupply;
      }
    }
  }
  return cloned;
}

function buildFlowFromSpec(sdk, sdkRoot, spec) {
  const cpcMap = loadCpcCatalog(sdk, sdkRoot);
  const flowType = String(spec.flow_type || "Product flow").trim();
  if (!["Product flow", "Waste flow", "Elementary flow"].includes(flowType)) {
    throw new Error(`Unsupported flow_type: ${flowType}`);
  }
  const uuid = String(spec.uuid || randomUUID()).trim().toLowerCase();
  const version = String(spec.version || "01.01.000").trim();
  const timestamp = String(spec.timestamp || nowUtcIso()).trim();

  // Initialize canonical skeleton via SDK createFlow
  const entity = sdk.createFlow({
    flowDataSet: {
      "@xmlns": "http://lca.jrc.it/ILCD/Flow",
      "@xmlns:common": "http://lca.jrc.it/ILCD/Common",
      "@xmlns:ecn": "http://eplca.jrc.ec.europa.eu/ILCD/Extensions/2018/ECNumber",
      "@xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
      "@version": "1.1",
      "@locations": "../ILCDLocations.xml",
      "@xsi:schemaLocation": "http://lca.jrc.it/ILCD/Flow ../../schemas/ILCD_FlowDataSet.xsd",
      flowInformation: {
        dataSetInformation: {
          "common:UUID": uuid,
        },
        quantitativeReference: {
          referenceToReferenceFlowProperty: "0",
        },
      },
      modellingAndValidation: {
        LCIMethod: {
          typeOfDataSet: flowType,
        },
        complianceDeclarations: {
          compliance: {
            "common:referenceToComplianceSystem": structuredClone(
              spec.compliance_system || DEFAULT_COMPLIANCE_SOURCE
            ),
            "common:approvalOfOverallCompliance": String(
              spec.approval_of_overall_compliance || "Not defined"
            ),
          },
        },
      },
      administrativeInformation: {
        dataEntryBy: {
          "common:timeStamp": timestamp,
          "common:referenceToDataSetFormat": structuredClone(
            spec.data_set_format || DEFAULT_FORMAT_SOURCE
          ),
          "common:referenceToPersonOrEntityEnteringTheData": structuredClone(
            spec.data_entry_person || DEFAULT_CONTACT
          ),
        },
        publicationAndOwnership: {
          "common:dataSetVersion": version,
          "common:permanentDataSetURI": String(
            spec.permanent_uri || permanentFlowUri(uuid, version)
          ),
          "common:referenceToOwnershipOfDataSet": structuredClone(
            spec.ownership || DEFAULT_CONTACT
          ),
        },
      },
    },
  });

  const doc = sanitizeFlowDocument(entity.toJSON());
  const fds = doc.flowDataSet;
  const fi = fds.flowInformation;
  const dsi = fi.dataSetInformation;

  const name = {
    baseName: normalizeLangListInput(spec.base_name, "base_name"),
  };
  if (flowType !== "Elementary flow") {
    name.treatmentStandardsRoutes = normalizeLangListInput(
      spec.treatment_standards_routes,
      "treatment_standards_routes"
    );
    name.mixAndLocationTypes = normalizeLangListInput(
      spec.mix_and_location_types,
      "mix_and_location_types"
    );
  } else {
    if (spec.treatment_standards_routes) {
      name.treatmentStandardsRoutes = normalizeLangListInput(
        spec.treatment_standards_routes,
        "treatment_standards_routes"
      );
    }
    if (spec.mix_and_location_types) {
      name.mixAndLocationTypes = normalizeLangListInput(
        spec.mix_and_location_types,
        "mix_and_location_types"
      );
    }
  }
  if (spec.name_flow_properties) {
    name.flowProperties = normalizeLangListInput(spec.name_flow_properties, "name_flow_properties");
  }
  dsi.name = name;

  if (spec.synonyms) {
    dsi["common:synonyms"] = normalizeLangListInput(spec.synonyms, "synonyms");
  }

  if (flowType === "Elementary flow") {
    if (!Array.isArray(spec.elementary_categories) || spec.elementary_categories.length === 0) {
      throw new Error("Elementary flow requires elementary_categories.");
    }
    dsi.classificationInformation = {
      "common:elementaryFlowCategorization": {
        "common:category": structuredClone(spec.elementary_categories),
      },
    };
  } else {
    const cpcClasses = Array.isArray(spec.cpc_classes)
      ? structuredClone(spec.cpc_classes)
      : buildCpcChain(spec.cpc_code, cpcMap);
    dsi.classificationInformation = {
      "common:classification": {
        "@name": "CPC",
        "common:class": cpcClasses,
      },
    };
  }

  if (spec.cas_number) {
    dsi.CASNumber = String(spec.cas_number).trim();
  }
  if (spec.sum_formula) {
    dsi.sumFormula = String(spec.sum_formula).trim();
  }
  dsi["common:generalComment"] = normalizeLangListInput(spec.general_comment, "general_comment");

  if (spec.location_of_supply) {
    fi.geography = { locationOfSupply: structuredClone(spec.location_of_supply) };
  }

  if (Array.isArray(spec.flow_properties) && spec.flow_properties.length > 0) {
    const entries = spec.flow_properties.map((fp, idx) => makeFlowPropertyEntry(fp, idx));
    fds.flowProperties = { flowProperty: entries.length === 1 ? entries[0] : entries };
  } else {
    const unit = spec.ref_unit || spec.unit;
    if (!unit && !spec.ref_fp_uuid) {
      throw new Error("spec must specify ref_unit (or flow_properties list).");
    }
    const primary = makeFlowPropertyEntry(
      {
        internal_id: "0",
        mean_value: "1.0",
        unit,
        fp_uuid: spec.ref_fp_uuid,
        fp_version: spec.ref_fp_version,
        short_desc_zh: spec.ref_fp_zh,
        short_desc_en: spec.ref_fp_en,
      },
      0
    );
    const extras = (spec.secondary_flow_properties ?? []).map((fp, idx) =>
      makeFlowPropertyEntry(fp, idx + 1)
    );
    fds.flowProperties = {
      flowProperty: extras.length > 0 ? [primary, ...extras] : primary,
    };
  }

  if (spec.preceding_version) {
    const pver = String(spec.preceding_version).trim();
    fds.administrativeInformation.publicationAndOwnership[
      "common:referenceToPrecedingDataSetVersion"
    ] = {
      "@type": "flow data set",
      "@refObjectId": uuid,
      "@version": pver,
      "@uri": `../flows/${uuid}_${pver}.xml`,
      "common:shortDescription": structuredClone(name.baseName),
    };
  }

  return sanitizeFlowDocument(sdk.createFlow(doc).toJSON());
}

function normalizeUpdateFlow(sdk, sdkRoot, payload) {
  const cpcMap = loadCpcCatalog(sdk, sdkRoot);
  const rawExisting = payload?.existing;
  const existing =
    [
      rawExisting,
      rawExisting?.json_ordered,
      rawExisting?.jsonOrdered,
      rawExisting?.content,
      rawExisting?.data?.json_ordered,
      rawExisting?.data?.jsonOrdered,
      rawExisting?.data?.content,
    ].find((candidate) => candidate && typeof candidate === "object" && candidate.flowDataSet) ?? null;
  if (!existing) {
    throw new Error("normalize-update requires 'existing' Flow JSON with flowDataSet.");
  }
  const patch = payload?.patch ?? {};
  const baseDoc = sanitizeFlowDocument(sdk.createFlow(structuredClone(existing)).toJSON());
  const fds = baseDoc.flowDataSet;
  const fi = fds.flowInformation;
  const dsi = fi.dataSetInformation;
  const admin = fds.administrativeInformation;
  const deb = admin.dataEntryBy;
  const pub = admin.publicationAndOwnership;

  const uuid = String(dsi["common:UUID"] || "").trim().toLowerCase();
  const prevVersion = String(pub["common:dataSetVersion"] || "").trim();

  if (patch.flow_type) {
    fds.modellingAndValidation.LCIMethod.typeOfDataSet = String(patch.flow_type).trim();
  }
  if (patch.base_name) {
    dsi.name.baseName = normalizeLangListInput(patch.base_name, "base_name");
  }
  if (patch.treatment_standards_routes !== undefined) {
    if (patch.treatment_standards_routes === null) {
      delete dsi.name.treatmentStandardsRoutes;
    } else {
      dsi.name.treatmentStandardsRoutes = normalizeLangListInput(
        patch.treatment_standards_routes,
        "treatment_standards_routes"
      );
    }
  }
  if (patch.mix_and_location_types !== undefined) {
    if (patch.mix_and_location_types === null) {
      delete dsi.name.mixAndLocationTypes;
    } else {
      dsi.name.mixAndLocationTypes = normalizeLangListInput(
        patch.mix_and_location_types,
        "mix_and_location_types"
      );
    }
  }
  if (patch.name_flow_properties !== undefined) {
    if (patch.name_flow_properties === null) {
      delete dsi.name.flowProperties;
    } else {
      dsi.name.flowProperties = normalizeLangListInput(
        patch.name_flow_properties,
        "name_flow_properties"
      );
    }
  } else if (patch.clear_name_flow_properties) {
    delete dsi.name.flowProperties;
  }

  if (patch.synonyms !== undefined) {
    if (patch.synonyms === null) {
      delete dsi["common:synonyms"];
    } else {
      dsi["common:synonyms"] = normalizeLangListInput(patch.synonyms, "synonyms");
    }
  }
  if (patch.general_comment !== undefined) {
    dsi["common:generalComment"] = normalizeLangListInput(
      patch.general_comment,
      "general_comment"
    );
  }
  if (patch.cas_number !== undefined) {
    if (patch.cas_number === null || patch.cas_number === "") {
      delete dsi.CASNumber;
    } else {
      dsi.CASNumber = String(patch.cas_number).trim();
    }
  }
  if (patch.cpc_code) {
    dsi.classificationInformation = {
      "common:classification": {
        "@name": "CPC",
        "common:class": buildCpcChain(patch.cpc_code, cpcMap),
      },
    };
  } else if (Array.isArray(patch.cpc_classes)) {
    dsi.classificationInformation = {
      "common:classification": {
        "@name": "CPC",
        "common:class": structuredClone(patch.cpc_classes),
      },
    };
  } else if (
    dsi.classificationInformation?.["common:classification"] &&
    !Array.isArray(dsi.classificationInformation["common:classification"]) &&
    !dsi.classificationInformation["common:classification"]["@name"]
  ) {
    const flowTypeNow = fds.modellingAndValidation?.LCIMethod?.typeOfDataSet;
    if (flowTypeNow !== "Elementary flow") {
      dsi.classificationInformation["common:classification"]["@name"] = "CPC";
    }
  }

  if (patch.location_of_supply !== undefined) {
    if (patch.location_of_supply === null || patch.location_of_supply === "") {
      delete fi.geography;
    } else {
      fi.geography = { locationOfSupply: structuredClone(patch.location_of_supply) };
    }
  }

  // Ensure known flow property references have bilingual shortDescriptions if repair_short_descriptions
  if (patch.repair_short_descriptions !== false) {
    const fpsRaw = fds.flowProperties?.flowProperty;
    const fpList = Array.isArray(fpsRaw) ? fpsRaw : fpsRaw ? [fpsRaw] : [];
    for (const fp of fpList) {
      const ref = fp?.referenceToFlowPropertyDataSet;
      if (ref && ref["@refObjectId"]) {
        const refKey = String(ref["@refObjectId"]).toLowerCase();
        const known = Object.hasOwn(KNOWN_FP_BY_UUID, refKey) ? KNOWN_FP_BY_UUID[refKey] : null;
        if (known) {
          ref["common:shortDescription"] = localized(known.zh, known.en);
          ref["@version"] = known.version;
          ref["@uri"] = `../flowproperties/${known.uuid}_${known.version}.xml`;
        }
      }
    }
    const comp = fds.modellingAndValidation?.complianceDeclarations?.compliance;
    const compList = Array.isArray(comp) ? comp : comp ? [comp] : [];
    for (const c of compList) {
      const sysRef = c?.["common:referenceToComplianceSystem"];
      if (
        sysRef &&
        String(sysRef["@refObjectId"] || "").toLowerCase() ===
          DEFAULT_COMPLIANCE_SOURCE["@refObjectId"]
      ) {
        c["common:referenceToComplianceSystem"] = structuredClone(DEFAULT_COMPLIANCE_SOURCE);
      }
    }
    if (
      deb["common:referenceToDataSetFormat"] &&
      String(deb["common:referenceToDataSetFormat"]["@refObjectId"] || "").toLowerCase() ===
        DEFAULT_FORMAT_SOURCE["@refObjectId"]
    ) {
      deb["common:referenceToDataSetFormat"] = structuredClone(DEFAULT_FORMAT_SOURCE);
    }
    if (!deb["common:referenceToPersonOrEntityEnteringTheData"]) {
      deb["common:referenceToPersonOrEntityEnteringTheData"] = structuredClone(
        patch.data_entry_person || DEFAULT_CONTACT
      );
    }
    for (const contactRef of [
      deb["common:referenceToPersonOrEntityEnteringTheData"],
      pub["common:referenceToOwnershipOfDataSet"],
    ]) {
      if (
        contactRef &&
        String(contactRef["@refObjectId"] || "").toLowerCase() ===
          DEFAULT_CONTACT["@refObjectId"]
      ) {
        Object.assign(contactRef, structuredClone(DEFAULT_CONTACT));
      }
    }
  }

  if (Array.isArray(patch.append_flow_properties) && patch.append_flow_properties.length > 0) {
    const existingRaw = fds.flowProperties?.flowProperty;
    const fpList = Array.isArray(existingRaw)
      ? structuredClone(existingRaw)
      : existingRaw
        ? [structuredClone(existingRaw)]
        : [];
    const maxIid = fpList.reduce((acc, item) => {
      const raw = item?.["@dataSetInternalID"];
      if (raw === undefined || raw === null || raw === "") return acc;
      const parsed = Number(raw);
      return Number.isInteger(parsed) && parsed >= 0 ? Math.max(acc, parsed) : acc;
    }, -1);
    patch.append_flow_properties.forEach((fpSpec, offset) => {
      fpList.push(makeFlowPropertyEntry(fpSpec, maxIid + 1 + offset));
    });
    fds.flowProperties = { flowProperty: fpList.length === 1 ? fpList[0] : fpList };
  } else if (Array.isArray(patch.flow_properties) && patch.flow_properties.length > 0) {
    const entries = patch.flow_properties.map((fp, idx) => makeFlowPropertyEntry(fp, idx));
    fds.flowProperties = { flowProperty: entries.length === 1 ? entries[0] : entries };
  }

  if (patch.data_entry_person) {
    deb["common:referenceToPersonOrEntityEnteringTheData"] = structuredClone(
      patch.data_entry_person
    );
  }
  if (patch.ownership) {
    pub["common:referenceToOwnershipOfDataSet"] = structuredClone(patch.ownership);
  }

  const nextVersion = patch.version ? String(patch.version).trim() : prevVersion;
  pub["common:dataSetVersion"] = nextVersion;
  if (patch.preceding_version) {
    const pver = String(patch.preceding_version).trim();
    pub["common:referenceToPrecedingDataSetVersion"] = {
      "@type": "flow data set",
      "@refObjectId": uuid,
      "@version": pver,
      "@uri": `../flows/${uuid}_${pver}.xml`,
      "common:shortDescription": structuredClone(dsi.name.baseName),
    };
  } else if (nextVersion !== prevVersion && prevVersion) {
    pub["common:referenceToPrecedingDataSetVersion"] = {
      "@type": "flow data set",
      "@refObjectId": uuid,
      "@version": prevVersion,
      "@uri": `../flows/${uuid}_${prevVersion}.xml`,
      "common:shortDescription": structuredClone(dsi.name.baseName),
    };
  } else if (pub["common:referenceToPrecedingDataSetVersion"]) {
    // Repair broken self-reference(s) when performing an in-place update without incrementing version
    const currentPred = pub["common:referenceToPrecedingDataSetVersion"];
    if (Array.isArray(currentPred)) {
      const kept = currentPred.filter(
        (entry) => String(entry?.["@version"] || "").trim() !== nextVersion
      );
      if (kept.length === 0) {
        delete pub["common:referenceToPrecedingDataSetVersion"];
      } else {
        pub["common:referenceToPrecedingDataSetVersion"] = kept.length === 1 ? kept[0] : kept;
      }
    } else if (String(currentPred["@version"] || "").trim() === nextVersion) {
      delete pub["common:referenceToPrecedingDataSetVersion"];
    }
  }

  if (pub["common:referenceToPrecedingDataSetVersion"] && dsi.name?.baseName) {
    const predNode = pub["common:referenceToPrecedingDataSetVersion"];
    if (Array.isArray(predNode)) {
      for (const entry of predNode) {
        if (entry && typeof entry === "object") {
          entry["common:shortDescription"] = structuredClone(dsi.name.baseName);
        }
      }
    } else if (typeof predNode === "object") {
      predNode["common:shortDescription"] = structuredClone(dsi.name.baseName);
    }
  }

  pub["common:permanentDataSetURI"] = String(
    patch.permanent_uri || permanentFlowUri(uuid, nextVersion)
  );
  deb["common:timeStamp"] = String(patch.timestamp || nowUtcIso()).trim();

  return sanitizeFlowDocument(sdk.createFlow(baseDoc).toJSON());
}

function validateFlowDocument(sdk, doc, fileLabel) {
  const checks = [];
  const entityFactory =
    sdk.createFlow ??
    (sdk.TidasFlow && ((d, cfg) => new sdk.TidasFlow(d, cfg)));

  const schemaResult = sdk.FlowSchema.safeParse(doc);
  if (!schemaResult.success) {
    checks.push({
      check: "FlowSchema.safeParse",
      issues: schemaResult.error?.issues ?? [{ message: "FlowSchema validation failed." }],
    });
  }

  if (entityFactory) {
    const baseConfig = { mode: "strict", throwOnError: false, deepValidation: false };
    const entity = entityFactory(structuredClone(doc), baseConfig);
    const res = entity.validateEnhanced?.() ?? entity.validate();
    if (!res.success) {
      checks.push({
        check: "TidasFlow",
        issues: res.error?.issues ?? res.validationIssues ?? [{ message: "TidasFlow validation failed." }],
      });
      const deepEntity = entityFactory(structuredClone(doc), {
        ...baseConfig,
        deepValidation: true,
      });
      const deepRes = deepEntity.validateEnhanced?.() ?? deepEntity.validate();
      if (!deepRes.success) {
        checks.push({
          check: "TidasFlow.deep",
          issues: deepRes.error?.issues ?? deepRes.validationIssues ?? [{ message: "Deep validation failed." }],
        });
      }
    }
  }

  const dsi = doc?.flowDataSet?.flowInformation?.dataSetInformation;
  const nameObj = dsi?.name;
  let composeLengths = [];
  if (typeof sdk.composeFlowName === "function") {
    const { description = [], issues: nameIssues = [] } = sdk.composeFlowName(nameObj) ?? {};
    composeLengths = description.map((entry) => ({
      language: entry["@xml:lang"],
      length: Array.from(String(entry["#text"] ?? "")).length,
    }));
    const lengthIssues = [];
    for (const item of composeLengths) {
      if (item.length >= 1000) {
        lengthIssues.push({
          code: "composed_flow_name_length",
          language: item.language,
          length: item.length,
          message: `Composed Flow name for '${item.language}' has length ${item.length} >= 1000 characters.`,
        });
      }
    }
    if (nameIssues.length > 0 || lengthIssues.length > 0) {
      checks.push({
        check: "composeFlowName",
        issues: [...nameIssues, ...lengthIssues],
      });
    }
  }

  if (
    dsi &&
    Object.hasOwn(dsi, "CASNumber") &&
    typeof sdk.isValidCASNumber === "function" &&
    !sdk.isValidCASNumber(dsi.CASNumber)
  ) {
    checks.push({
      check: "isValidCASNumber",
      issues: [
        {
          path: ["flowDataSet", "flowInformation", "dataSetInformation", "CASNumber"],
          value: dsi.CASNumber,
          message: `Invalid CAS registry number: ${dsi.CASNumber}`,
        },
      ],
    });
  }

  // Classify hierarchy validation covering Product flow AND Waste flow AND Elementary flow
  const flowType = doc?.flowDataSet?.modellingAndValidation?.LCIMethod?.typeOfDataSet;
  const ci = dsi?.classificationInformation;
  if (flowType === "Product flow" || flowType === "Waste flow") {
    const rawCc = ci?.["common:classification"];
    const cc = Array.isArray(rawCc) ? rawCc[0] : rawCc;
    const classes = Array.isArray(cc?.["common:class"])
      ? cc["common:class"]
      : cc?.["common:class"]
        ? [cc["common:class"]]
        : [];
    if (classes.length === 0) {
      checks.push({
        check: "classificationHierarchy",
        issues: [{ message: `${flowType} is missing CPC classification classes.` }],
      });
    } else if (typeof sdk.validateProductFlowsClassificationHierarchy === "function") {
      const clsRes = sdk.validateProductFlowsClassificationHierarchy(classes);
      if (!clsRes.valid) {
        checks.push({
          check: "classificationHierarchy",
          issues: (clsRes.errors ?? ["Invalid CPC classification hierarchy."]).map((msg) => ({
            message: msg,
          })),
        });
      }
    }
  } else if (flowType === "Elementary flow") {
    const rawEc = ci?.["common:elementaryFlowCategorization"];
    const ec = Array.isArray(rawEc) ? rawEc[0] : rawEc;
    const cats = Array.isArray(ec?.["common:category"])
      ? ec["common:category"]
      : ec?.["common:category"]
        ? [ec["common:category"]]
        : [];
    if (cats.length === 0) {
      checks.push({
        check: "classificationHierarchy",
        issues: [{ message: "Elementary flow is missing category hierarchy." }],
      });
    } else if (typeof sdk.validateElementaryFlowsClassificationHierarchy === "function") {
      const catRes = sdk.validateElementaryFlowsClassificationHierarchy(cats);
      if (!catRes.valid) {
        checks.push({
          check: "classificationHierarchy",
          issues: (catRes.errors ?? ["Invalid elementary category hierarchy."]).map((msg) => ({
            message: msg,
          })),
        });
      }
    }
  }

  return {
    file: fileLabel,
    ok: checks.length === 0,
    compose_lengths: composeLengths,
    checks,
  };
}

function main() {
  const { cliEntry, subcommand, rest, useStdin } = parseArgs(process.argv.slice(2));
  const { sdk, sdkRoot } = loadSdk(cliEntry);

  if (subcommand === "build") {
    const spec = JSON.parse(readFileSync(0, "utf8"));
    const document = buildFlowFromSpec(sdk, sdkRoot, spec);
    process.stdout.write(JSON.stringify({ ok: true, document }, null, 2) + "\n");
    return;
  }

  if (subcommand === "normalize-update") {
    const payload = JSON.parse(readFileSync(0, "utf8"));
    const document = normalizeUpdateFlow(sdk, sdkRoot, payload);
    process.stdout.write(JSON.stringify({ ok: true, document }, null, 2) + "\n");
    return;
  }

  if (subcommand === "validate") {
    const results = [];
    if (useStdin) {
      const doc = JSON.parse(readFileSync(0, "utf8"));
      results.push(validateFlowDocument(sdk, doc, "<stdin>"));
    } else {
      if (rest.length === 0) {
        throw new Error("validate requires --stdin or one or more file paths.");
      }
      for (const fp of rest) {
        const doc = JSON.parse(readFileSync(fp, "utf8"));
        results.push(validateFlowDocument(sdk, doc, fp));
      }
    }
    const ok = results.every((r) => r.ok);
    process.stdout.write(JSON.stringify({ ok, results }, null, 2) + "\n");
    if (!ok) {
      process.exitCode = 1;
    }
    return;
  }

  throw new Error(`Unknown subcommand '${subcommand}'. Expected build | normalize-update | validate.`);
}

export { loadSdk, buildFlowFromSpec, normalizeUpdateFlow, validateFlowDocument };

if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    main();
  } catch (error) {
    process.stderr.write(
      JSON.stringify({ ok: false, error: error instanceof Error ? error.message : String(error) }) + "\n"
    );
    process.exitCode = 2;
  }
}
