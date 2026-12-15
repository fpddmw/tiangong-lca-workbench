# Joint production and release accounting

Use a common period, facility and unit basis for each batch. Separate designed and observed figures. Resolve conversions, moisture, inventories and transfers first. Only apply this additive check when the outputs and shared loads have a common attributional basis. Substitution, avoided production and unresolved joint references need their own documented treatment.

For each product, gross quantity equals internal returns plus discarded plus net external quantity. Verify quality and sale or other disposition from the primary evidence. Reconcile the sum of each allocated shared load to the common total. Then add dedicated loads and multiply by the reference amount divided by the net quantity. Keep captured material separate from the emission released. Trace its destination. The arithmetic tool cannot establish that a measured burden was allocated appropriately.

The following fictional batch illustrates the optional format. Store calculations outside dataset staging. Replace every illustrative value and source locator. Supply all shared burdens, including an explicit zero when supported.

```json
{
  "facility": "Illustrative line", "period": "one batch", "boundary": "unit operation",
  "method": "attributional",
  "shared": {"electricity": {"amount": 120, "unit": "kWh", "evidence": "example sheet A"}},
  "products": [
    {"product": "P", "gross": {"amount": 90, "unit": "kg"},
     "internal": {"amount": 10, "unit": "kg"}, "discarded": {"amount": 0, "unit": "kg"},
     "net": {"amount": 80, "unit": "kg"}, "reference": {"amount": 1, "unit": "kg"},
     "disposition": "shipped", "evidence": "example sheet B", "basis": "net mass",
     "allocated_shared": {"electricity": {"amount": 96, "unit": "kWh"}},
     "dedicated": {"electricity": {"amount": 4, "unit": "kWh", "evidence": "example meter C"}}},
    {"product": "Q", "gross": {"amount": 20, "unit": "kg"},
     "internal": {"amount": 0, "unit": "kg"}, "discarded": {"amount": 0, "unit": "kg"},
     "net": {"amount": 20, "unit": "kg"}, "reference": {"amount": 1, "unit": "kg"},
     "disposition": "shipped", "evidence": "example sheet B", "basis": "net mass",
     "allocated_shared": {"electricity": {"amount": 24, "unit": "kWh"}}}
  ]
}
```

```sh
.venv/bin/tiangong-lci-tools evidence-table account work/batch.json --json
```

The example yields 1.25 and 1.2 kWh per kilogram. Do not infer that mass allocation applies to other products. For each contested figure, optionally supply `conflicts` entries with `item`, `options` containing the original values and `evidence`, a zero-based `selected` index and a `reason`. For a capture-only treatment stage use `treatment` entries with `item`, `evidence`, `generated`, `captured`, `released` quantities and a `destination`. Add reaction or stock-change terms separately in your working calculation if generation and release alone do not close.
