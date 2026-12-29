from pathlib import Path

import gemmi
import pytest

from app.coarse_grain.backbone import collect_backbone, pair_key


@pytest.mark.parametrize(
    ("o3_p", "p_p", "label", "connected"),
    [
        (1.6, 9.0, 10, True),
        (2.399, 6.0, 4, True),
        (2.4, 6.0, 4, True),
        (2.401, 6.0, 4, False),
        (None, 7.49, 4, False),
        (None, 7.5, 4, False),
        (None, 6.0, 10, False),
        (None, None, 4, False),
    ],
)
def test_input_backbone(
    test_data_dir: Path,
    o3_p: float | None,
    p_p: float | None,
    label: int,
    connected: bool,
) -> None:
    source = gemmi.read_structure(str(test_data_dir / "1EHZ.cif"))
    chain = source[0][0]
    previous, current = chain[2], chain[3]
    previous.label_seq, current.label_seq = 3, label
    source.connections.clear()
    for name, distance in (("O3'", o3_p), ("P", p_p)):
        atom = previous.find_atom(name, "A")
        assert atom is not None
        if distance is None:
            atom.altloc = "B"
        else:
            atom.pos = gemmi.Position(distance, 0, 0)
    phosphorus = current.find_atom("P", "A")
    assert phosphorus is not None
    phosphorus.pos = gemmi.Position(0, 0, 0)
    key = pair_key(source[0].num, chain.name, previous, current)
    links = collect_backbone(source)
    assert (links[key] is None) == connected
    assert pair_key(source[0].num, chain.name, previous, chain[4]) not in links


@pytest.mark.parametrize(
    ("p_altloc", "o2_altloc", "connected"),
    [("\0", "\0", True), ("A", "A", True), ("A", "C", False), ("C", "A", False)],
)
def test_explicit_reversed_o2_p_link(
    test_data_dir: Path, p_altloc: str, o2_altloc: str, connected: bool
) -> None:
    source = gemmi.read_structure(str(test_data_dir / "1EHZ.cif"))
    chain = source[0][0]
    previous, current = chain[2], chain[3]
    source.connections.clear()
    oxygen = previous.find_atom("O3'", "A")
    assert oxygen is not None
    oxygen.pos = gemmi.Position(100, 0, 0)
    key = pair_key(source[0].num, chain.name, previous, current)
    assert collect_backbone(source)[key] is not None
    connection = gemmi.Connection()
    connection.type = gemmi.ConnectionType.Covale
    connection.asu = gemmi.Asu.Same
    for partner, residue, name, altloc in (
        (connection.partner1, current, "P", p_altloc),
        (connection.partner2, previous, "O2'", o2_altloc),
    ):
        atom = residue.find_atom(name, "A")
        assert atom is not None
        atom.altloc = altloc
        partner.altloc = altloc
        partner.chain_name = chain.name
        partner.res_id.name = residue.name
        partner.res_id.seqid = residue.seqid
        partner.atom_name = name
    source.connections.append(connection)
    assert (collect_backbone(source)[key] is None) == connected
