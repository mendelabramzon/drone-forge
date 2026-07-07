# Component Market Research - Asian Vendor Pass - 2026-07-07

Scope: enrich existing seed components with supplier/source metadata from
official Asian manufacturer or direct-store sources. This pass intentionally
does not promote any parameter above P0; market pages are source evidence, not
bench validation.

## Sources Parsed

| Source | Region | Catalog Signals Used |
|---|---|---|
| T-Motor UAV site and official store | China, Jiangxi direct export | Product family, store price, MOQ/pack normalization, test-table source links |
| Gens Ace / Tattu official store | China brand, US/EU warehouses | Battery category/source attribution for Tattu UAV packs |
| Holybro official store | China, Shenzhen direct store | SKU, current price, Shopify package weight, board specs, GNSS comparison table |
| Hobbywing official China catalog | China, Shenzhen | UAV ESC family/source attribution |

## Seed Updates

Updated representative propulsion and battery records in
`droneforge/db/seed/propulsion.json`:

- `motor.tmotor.u8ii-kv100`
- `motor.tmotor.mn4006-kv380`
- `motor.tmotor.u10ii-kv100`
- `motor.tmotor.mn3510-kv360`
- `esc.tmotor.alpha-60a-lv`
- `esc.hobbywing.xrotor-40a`
- Tattu 4S/6S/12S packs already present in the seed DB

Updated representative avionics/GNSS records in
`droneforge/db/seed/avionics.json`:

- `fc.cubepilot.cube-orange-plus`
- `fc.holybro.pixhawk6x`
- `fc.holybro.kakute-h7`
- `sensor.holybro.h-rtk-f9p`
- `sensor.holybro.m10`

## Handling Rules

- Direct-store prices were copied only where the page clearly matched the seed
  SKU or package. Multi-pack prices were normalized to unit cost when the seed
  record is one purchasable item.
- Product physics parameters remain P0 unless they already were P2/P3 from
  bench or fleet data.
- Generic catalog/category pages are used only for `vendor`, `region`,
  `datasheet_uri`, and attachment provenance, not for numerical corrections.
- Parts without exact official SKU pages remain unchanged except for
  source-attribution fields.

## Follow-Up

- Add `country_of_origin`, `warehouse_region`, `restricted_party_risk`, and
  `last_market_check_utc` fields when the compliance track starts.
- Add a `df db refresh-market` importer that writes review candidates rather
  than directly mutating approved components.
- Bench-test high-impact P0 propulsion entries before using market datasheets
  to change sizing-critical values.
