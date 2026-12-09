"""Synthetic acceptance rehearsal; not real EDA evidence."""
from m6eda.audit import audit
from m6eda.plan import propose_footprint, digest
from m6eda.simulate import simulate

def rehearse():
    row={"ref":"R1","footprint":"0603"}
    p={"schematic":[row,{"ref":"C1","footprint":""}],"pcb":[row]}
    findings=audit(p)
    base=digest(p)
    plan=propose_footprint(p,"schematic","R1","0805")
    result=simulate(p,plan)
    return {"verification":"synthetic-only","cases":[
        {"id":"component","passed":any(x["rule"]=="missing_field" and x["ref"]=="C1" for x in findings)},
        {"id":"consistency","passed":any(x["rule"]=="missing_on_pcb" and x["ref"]=="C1" for x in findings)},
        {"id":"revision","passed":digest(p)==base and result["project"]["schematic"][0]["footprint"]=="0805"}
    ]}
