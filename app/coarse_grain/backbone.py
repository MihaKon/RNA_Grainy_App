from collections import defaultdict
from itertools import pairwise

from gemmi import Asu, Chain, MonLib, Residue, RKind, Structure, Topo, prepare_topology

from app.coarse_grain.residues import SUPPORTED_ALTLOCS

ResidueId = tuple[str, str, str]
Pair = tuple[int, str, ResidueId, ResidueId]
Backbone = dict[Pair, str | None]


def _position(residue: Residue) -> ResidueId:
    return str(residue.seqid), residue.segment, residue.subchain


def pair_key(model: int, chain: str, previous: Residue, current: Residue) -> Pair:
    return model, chain, _position(previous), _position(current)


def _filter_altlocs(chain: Chain) -> None:
    empty = []
    for i, residue in enumerate(chain):
        for j in reversed(range(len(residue))):
            if residue[j].altloc not in SUPPORTED_ALTLOCS:
                del residue[j]
        if not residue:
            empty.append(i)

    if not empty:
        return

    # Keep one empty residue at a missing position so its neighbors cannot bond.
    occupied = {_position(residue) for residue in chain if residue}
    for i in reversed(empty):
        position = _position(chain[i])
        if position in occupied:
            del chain[i]
        else:
            occupied.add(position)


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
            and a.altloc in SUPPORTED_ALTLOCS
            and b.altloc in SUPPORTED_ALTLOCS
        ):
            return True
    return False


def _skip_reason(topology: Topo, links: list[Topo.Link]) -> str | None:
    reason = "No backbone connection detected in the input structure."
    for link in links:
        if not _backbone_bond(topology, link):
            continue
        if link.asu != Asu.Different:
            return None
        reason = "The backbone bond connects crystallographic symmetry mates."
    return reason


def collect_backbone(structure: Structure) -> Backbone:
    links = structure.connections
    for i in reversed(range(len(links))):
        link = links[i]
        if (
            link.partner1.altloc not in SUPPORTED_ALTLOCS
            or link.partner2.altloc not in SUPPORTED_ALTLOCS
        ):
            del links[i]

    monlib = MonLib()
    connections: Backbone = {}
    for index, model in enumerate(structure):
        if not len(model):
            continue
        for chain in model:
            _filter_altlocs(chain)
        topology = prepare_topology(structure, monlib, model_index=index)
        extras: dict[frozenset[Residue], list[Topo.Link]] = defaultdict(list)
        for extra in topology.extras:
            extras[frozenset((extra.res1, extra.res2))].append(extra)
        for chain in model:
            for prev, curr in pairwise(chain):
                candidates = [
                    link
                    for link in topology.links_to_previous(curr)
                    if link.res1 == prev
                ]
                candidates.extend(extras.get(frozenset((prev, curr)), ()))
                key = pair_key(model.num, chain.name, prev, curr)
                connections[key] = _skip_reason(topology, candidates)
    return connections
