// Read-only EasyEDA Pro standalone script. Run in a public demo document.
(async () => {
  const report = {schema: "m6-web-probe-v1", scope: "active editor; not full project", results: {}};
  for (const [side, api] of [["schematic", eda.sch_PrimitiveComponent], ["pcb", eda.pcb_PrimitiveComponent]]) {
    try {
      const rows = await api.getAll();
      report.results[side] = {ok: true, count: rows.length, components: rows.map(row => ({
        ref: typeof row.getState_Designator === "function" ? row.getState_Designator() : null
      }))};
    } catch (error) {
      report.results[side] = {ok: false, error: String(error)};
    }
  }
  console.log(JSON.stringify(report, null, 2));
})();
