from pathlib import Path

import gemmi
import pytest

from app.coarse_grain.models import SPQRModel
from app.coarse_grain.report import ConversionReportCollector


@pytest.mark.parametrize("extension", ["pdb", "cif"])
def test_spqr_base_frame_and_connections(test_data_dir: Path, extension: str) -> None:
    source = gemmi.read_structure(str(test_data_dir / f"1EHZ.{extension}"))
    cg = SPQRModel().get_coarse_grain_structure(source)
    sites = {a.name: a.pos.tolist() for a in cg[0][0][0]}
    # Reference positions from pdb2spqr.py, rounded to PDB precision.
    expected = {
        "PHOS": [50.626, 49.730, 50.573],
        "SUGR": [51.366, 48.482, 54.703],
        "BASE": [52.963, 43.703, 53.673],
        "XVEC": [53.503, 43.388, 54.454],
        "YVEC": [53.235, 42.891, 53.157],
    }
    assert sites.keys() == expected.keys()
    for name, position in expected.items():
        assert sites[name] == pytest.approx(position, abs=0.00051)
    assert cg[0].count_atom_sites() == 380
    assert len(cg.connections) == 76 * 5 + 75


def test_spqr_preserves_missing_terminal_phosphate_and_repairs_base(
    test_data_dir: Path,
) -> None:
    source = gemmi.read_structure(str(test_data_dir / "1RNA.pdb"))
    source[0][0][1].remove_atom("C6", "*")
    collector = ConversionReportCollector(source)
    cg = SPQRModel().get_coarse_grain_structure(source, collector)
    sites = {a.name: a.pos.tolist() for a in cg[0][0][0]}
    assert "PHOS" not in sites
    assert sites["SUGR"] == pytest.approx([12.240, 11.489, 24.117], abs=0.00051)
    assert len(cg[0][0][1]) == 5
    assert any(e.estimated_atoms == ["C6"] for e in collector.report.residues)


def test_degenerate_spqr_frame_leaves_a_gap(test_data_dir: Path) -> None:
    source = gemmi.read_structure(str(test_data_dir / "1EHZ.cif"))
    for atom in source[0][0][2]:
        if atom.name in ("C2", "C4", "C6"):
            atom.pos = gemmi.Position(0, 0, 0)
    collector = ConversionReportCollector(source)
    cg = SPQRModel().get_coarse_grain_structure(source, collector)
    assert all(r.seqid.num != 3 for r in cg[0][0])
    assert collector.report.skipped_residues == 1
    assert any("geometry" in e.failures for e in collector.report.residues)
    connections = {
        (bond.partner1.res_id.seqid.num, bond.partner2.res_id.seqid.num)
        for bond in cg.connections
    }
    assert (1, 2) in connections
    assert (4, 5) in connections
    assert (2, 4) not in connections
    assert (4, 2) not in connections
