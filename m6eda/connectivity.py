"""Compare normalized net partitions, independent of net names."""
def partitions(nets):
    if not isinstance(nets,list):
        raise ValueError("nets must be a list")
    seen=set()
    result=set()
    for net in nets:
        if not isinstance(net,list) or not net:
            raise ValueError("net must contain endpoints")
        group=set()
        for endpoint in net:
            if not isinstance(endpoint,list) or len(endpoint)!=2 or not all(isinstance(v,str) and v.strip() for v in endpoint):
                raise ValueError("endpoint must be [ref,pin]")
            key=tuple(endpoint)
            if key in seen:
                raise ValueError("endpoint assigned more than once")
            seen.add(key)
            group.add(key)
        result.add(tuple(sorted(group)))
    return result

def compare_nets(schematic,pcb):
    a,b=partitions(schematic),partitions(pcb)
    return {"missing_partitions":sorted(a-b),"extra_partitions":sorted(b-a)}
