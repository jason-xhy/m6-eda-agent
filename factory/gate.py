"""Pure governance state machine; caller identities are claims, not authentication."""
import re

def sha(value):
    if not isinstance(value,str) or not re.fullmatch(r"[0-9a-f]{40}",value):
        raise ValueError("invalid commit")
    return value

def start(ticket,spec_digest,builder):
    if not all(isinstance(x,str) and x.strip() for x in (ticket,spec_digest,builder)):
        raise ValueError("missing ticket, spec or builder")
    return {"ticket":ticket,"spec":spec_digest,"builder":builder,"state":"specified"}

def built(state,actor,candidate):
    if state["state"]!="specified" or actor!=state["builder"]:
        raise ValueError("invalid build transition")
    return dict(state,state="built",candidate=sha(candidate))

def evaluated(state,actor,candidate,spec_digest,passed,evidence):
    if state["state"]!="built" or not actor or actor==state["builder"]:
        raise ValueError("independent evaluator required")
    if candidate!=state["candidate"] or spec_digest!=state["spec"] or not evidence or type(passed) is not bool:
        raise ValueError("invalid evaluation evidence")
    return dict(state,state="evaluated" if passed else "rejected",evaluator=actor,evidence=evidence)

def approved(state,actor,candidate,ci_passed,human_approved):
    if state["state"]!="evaluated" or not actor or actor in (state["builder"],state["evaluator"]):
        raise ValueError("independent approver required")
    if candidate!=state["candidate"] or ci_passed is not True or human_approved is not True:
        raise ValueError("merge gates unmet")
    return dict(state,state="eligible_for_merge",approver=actor)
