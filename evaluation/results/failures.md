# Failures of the chosen model (Nemotron 3 Ultra)

5 of 35 answers were wrong. The types come from the course guidelines: did not call a tool, wrong tool,
wrong argument, made up an answer. The SQL is the argument of `run_select_query`.
Claude proposed the types and Ori approved them.

| Question | What happened | Type |
|---|---|---|
| J8 | Counted orders by `OrderDate` and not by `ShippedDate`, so orders that had not shipped yet were counted too. | wrong argument |
| S4 | Checked only `ShippedDate IS NULL`, and missed orders that shipped after 2023-10-28. | wrong argument |
| N2 | The 8 customers are right, but the query compared them only with the top 10 of 2019, so their 2019 revenue was shown as 0. All 8 did order in 2019. | wrong argument |
| A1 | Found two customers named IT, but counted their orders together: 335 instead of 176 and 159. | wrong argument |
| J7 | Wrote that there are 91 customers. No tool returned this number; there are 93. | made up an answer |

| Type | Count |
|---|---|
| did not call a tool | 0 |
| wrong tool | 0 |
| wrong argument | 4 |
| made up an answer | 1 |

S4 and A1 were wrong in both models.