from itertools import pairwise

from gemmi import MonLib, Residue, RKind, Structure, Topo, prepare_topology

ResidueId = tuple[str, str, str]
Pair = tuple[int, str, ResidueId, ResidueId]
Backbone = dict[Pair, str | None]


def pair_key(model: int, chain: str, previous: Residue, current: Residue) -> Pair:
    return (
        model,
        chain,
        (str(previous.seqid), previous.segment, previous.subchain),
        (str(current.seqid), current.segment, current.subchain),
    )


def _backbone_bond(topology: Topo, link: Topo.Link) -> bool:
    if not link.link_id or link.link_id == "gap":
        return False
    for rule in link.link_rules:
        if rule.rkind != RKind.Bond:
            continue
        a, b = topology.bonds[rule.index].atoms
        if a.name == "P":
            a, b = b, a
        if (
            a.name in ("O3'", "O2'")
            and b.name == "P"
            and a.altloc in ("\0", "A")
            and b.altloc in ("\0", "A")
        ):
            return True
    return False


def collect_backbone(structure: Structure) -> Backbone:
    monlib = MonLib()
    connections: Backbone = {}
    for index, model in enumerate(structure):
        if not len(model):
            continue
        topology = prepare_topology(structure, monlib, model_index=index)
        extras = {
            frozenset((link.res1, link.res2))
            for link in topology.extras
            if _backbone_bond(topology, link)
        }
        for chain in model:
            for prev, curr in pairwise(chain):
                linked = frozenset((prev, curr)) in extras or any(
                    link.res1 == prev and _backbone_bond(topology, link)
                    for link in topology.links_to_previous(curr)
                )
                key = pair_key(model.num, chain.name, prev, curr)
                connections[key] = (
                    None
                    if linked
                    else "No backbone connection detected in the input structure."
                )
    return connections
