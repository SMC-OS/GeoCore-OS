# Pilot kitchen: the working behind the expected results

Synthetic job. These figures were worked out by hand and committed before the
journey was first run, so the software is checked against them and not the other
way round. The machine-readable copy is `tests/data/kitchen_journey_expected.json`.

## Stone

Slab: 3200 x 1600 mm = 5.12 m². Waste allowance: 15%.

| Piece | Size (mm) | Area |
| --- | --- | --- |
| Worktop, L-shape | 3000 x 600 + (2400 - 600) x 600 | 1.80 + 1.08 = 2.88 m² |
| Island | 2400 x 1000 | 2.40 m² |
| Waterfall panels, 2 | 900 x 1000 | 1.80 m² |
| Splashback | 3000 x 600 | 1.80 m² |
| **Total** | | **8.88 m²** |

- Cut-outs: sink 540 x 440 = 0.2376 m², hob 560 x 490 = 0.2744 m², together 0.512 m². Finished area 8.88 - 0.512 = **8.368 m²**.
- With waste: 8.88 x 1.15 = **10.212 m²**, of which 1.332 m² is allowance.
- Slabs: the area alone suggests 2 (10.212 / 5.12 = 1.99). That is wrong in practice. No other piece fits beside the island on its slab, and the other pieces come to 6.48 m², more than one slab. So the answer is **3**.
- Polished edges: L fronts 2400 + 1800, island 2 x 2400, panels 2 x 2 x 900 = **12.6 m**.
- Mitres, both faces: island 2 x 1000, panels 2 x 1000 = **4.0 m**. Joint in the L: **0.6 m**. Sink polish 2 x (540 + 440) = **1.96 m**.

## Price

| Cost | Working | Amount |
| --- | --- | --- |
| Slabs | 3 x 420.00 | 1,260.00 |
| Edge polishing | 12.6 m x 28.50 | 359.10 |
| Cut-outs | 2 x 45.00 | 90.00 |
| Templating labour | | 150.00 |
| Transport | | 95.00 |
| Installation | 2 x 240.00 | 480.00 |
| **Total** | | **2,434.10** |

Selling price 4,350.00 + old worktop removal 120.00 = 4,470.00. Less 5% (223.50) = **4,246.50 net**. VAT 20% = 849.30. **Total 5,095.80**.
Profit 4,246.50 - 2,434.10 = 1,812.40, or 42.68%.
Stages 40% / 40% / balance: 2,038.32 + 2,038.32 + 1,019.16 = 5,095.80.

## Buying and cutting

- Alpha: 3 x 415.00 + 60.00 delivery = 1,305.00 net, 1,566.00 with VAT. Beta: 3 x 440.00 = 1,320.00. Alpha is cheaper.
- Two slabs accepted and one rejected; the replacement comes later.
- Used 3.60 + 2.40 + 2.88 = 8.88 m². One 2400 x 500 remnant = 1.20 m². Waste 15.36 - 8.88 - 1.20 = 5.28 m² = 34.38%.

## Result

- Variation: 180.00 + 36.00 VAT. Revised contract 4,426.50 net, 5,311.80 with VAT, all invoiced and received.
- Cost: slabs 1,305.00, polishing and cut-outs 449.10, templating 150.00, transport 95.00, installation 500.00 = **2,499.10**.
- Profit 4,426.50 - 2,499.10 = **1,927.40**, or 43.54%.
- Cash: 5,311.80 in, 1,566.00 out to the stone supplier = 3,745.80. The other costs have no supplier invoice, so GeoCore reports that it does not know whether they were paid.

These prices are made up for the exercise. They are not market rates.
