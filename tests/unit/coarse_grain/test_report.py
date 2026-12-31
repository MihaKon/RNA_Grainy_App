from pathlib import Path

import gemmi
import pytest

from app.coarse_grain.models import (
    BaseCoarseGrainModel,
    IFoldRNAModel,
    Nares2PModel,
    SimModel,
)
from app.coarse_grain.report import ConversionReportCollector
from app.coarse_grain.residues import BASE_ATOMS
from app.models.form import SupportedFormats
from app.services.structure_serialization import (
    coarse_structure_to_cif_string,
    coarse_structure_to_pdb_string,
)


def source_structure(test_data_dir: Path) -> gemmi.Structure:
    return gemmi.read_structure(str(test_data_dir / "1EHZ.cif"))


@pytest.mark.parametrize("model_class", [SimModel, IFoldRNAModel])
def test_alternate_residue_names_share_one_position(
    test_data_dir: Path, model_class: type[BaseCoarseGrainModel]
) -> None:
    source = source_structure(test_data_dir)
    model = model_class()
    baseline = ConversionReportCollector(source)
    expected = model.get_coarse_grain_structure(source, baseline)
    chain = source[0][0]
    original_name = chain[2].name
    for atom in chain[2]:
        atom.altloc = "A"
    alternate = chain[2].clone()
    alternate.name = "U" if original_name != "U" else "G"
    for atom in alternate:
        atom.altloc = "B"
    chain.add_residue(alternate, 3)
    before = source.make_mmcif_document().as_string()

    collector = ConversionReportCollector(source)
    actual = model.get_coarse_grain_structure(source, collector)
    report = collector.report
    assert (
        actual.make_mmcif_document().as_string()
        == expected.make_mmcif_document().as_string()
    )
    assert source.make_mmcif_document().as_string() == before
    assert report.skipped_connections == baseline.report.skipped_connections
    assert report.skipped_residues == baseline.report.skipped_residues
    assert report.skipped_beads == baseline.report.skipped_beads
    assert report.modified_residues == baseline.report.modified_residues
    (entry,) = [r for r in report.residues if r.residue_id == "3"]
    assert entry.residue_name == original_name
    assert entry.ignored_altlocs == ["B"]


def test_unsupported_position_does_not_bridge_close_neighbors(
    test_data_dir: Path,
) -> None:
    source = source_structure(test_data_dir)
    chain = source[0][0]
    for atom in chain[2]:
        atom.altloc = "B"
    oxygen = chain[1].find_atom("O3'", "A")
    phosphorus = chain[3].find_atom("P", "A")
    assert oxygen is not None and phosphorus is not None
    oxygen.pos = phosphorus.pos + gemmi.Position(1.6, 0, 0)
    collector = ConversionReportCollector(source)
    SimModel().get_coarse_grain_structure(source, collector)
    report = collector.report
    assert report.skipped_residues == 1
    assert any(
        e.source_residue == "2" and e.target_residue == "4"
        for e in report.skipped_connections
    )
    (entry,) = [r for r in report.residues if r.residue_id == "3"]
    assert entry.status == "skipped"
    assert entry.ignored_altlocs == ["B"]


@pytest.mark.parametrize("model_class", [SimModel, IFoldRNAModel, Nares2PModel])
def test_reporting_preserves_output_and_counts_all_models(
    test_data_dir: Path, model_class: type[BaseCoarseGrainModel]
) -> None:
    source = source_structure(test_data_dir)
    second = source[0].clone()
    second.num = 7
    source.add_model(second)
    before = source.make_mmcif_document().as_string()
    model = model_class()
    expected = model.get_coarse_grain_structure(source)
    collector = ConversionReportCollector(source)
    actual = model.get_coarse_grain_structure(source, collector)
    assert (
        actual.make_mmcif_document().as_string()
        == expected.make_mmcif_document().as_string()
    )
    assert collector.report.created_beads == sum(m.count_atom_sites() for m in actual)
    assert {entry.model for entry in collector.report.residues} == {1, 7}
    assert source.make_mmcif_document().as_string() == before


@pytest.mark.parametrize("remove_base", [False, True])
def test_report_records_actual_estimation_or_whole_residue_skip(
    test_data_dir: Path, remove_base: bool
) -> None:
    source = source_structure(test_data_dir)
    residue = next(r for r in source[0][0] if r.name == "A")
    seqid = str(residue.seqid)
    missing = BASE_ATOMS["A"] if remove_base else {"C4'"}
    for index in range(len(residue) - 1, -1, -1):
        if residue[index].name in missing:
            del residue[index]
    collector = ConversionReportCollector(source)
    SimModel().get_coarse_grain_structure(source, collector)
    entry = next(e for e in collector.report.residues if e.residue_id == seqid)
    if remove_base:
        assert entry.status == "skipped"
        assert entry.failures
        assert entry.skipped_beads
        assert not entry.created_beads
        assert not entry.estimated_atoms
        assert collector.report.skipped_residues == 1
    else:
        assert entry.status == "converted"
        assert entry.missing_atoms == ["C4'"]
        assert entry.estimated_atoms == ["C4'"]
        assert "C4'" in entry.created_beads
        assert not entry.failures


def test_terminal_phosphate_is_reported_without_repair(test_data_dir: Path) -> None:
    source = source_structure(test_data_dir)
    residue = source[0][0][0]
    for index in range(len(residue) - 1, -1, -1):
        if residue[index].name in {"P", "OP1", "OP2"}:
            del residue[index]
    collector = ConversionReportCollector(source)
    SimModel().get_coarse_grain_structure(source, collector)
    entry = next(e for e in collector.report.residues if e.residue_id == "1")
    assert entry.terminal_phosphate_absent
    assert entry.status == "converted"
    assert "P" in entry.skipped_beads
    assert not entry.estimated_atoms


@pytest.mark.parametrize("model_class", [SimModel, Nares2PModel])
def test_input_break_is_reported_even_for_close_beads(
    test_data_dir: Path, model_class: type[BaseCoarseGrainModel]
) -> None:
    source = source_structure(test_data_dir)
    oxygen = source[0][0][2].find_atom("O3'", "A")
    assert oxygen is not None
    oxygen.pos = oxygen.pos + gemmi.Position(50, 0, 0)
    collector = ConversionReportCollector(source)
    model_class().get_coarse_grain_structure(source, collector)
    entry = next(
        e
        for e in collector.report.skipped_connections
        if e.source_residue == "3" and e.target_residue == "4"
    )
    assert entry.reason and "No backbone connection" in entry.reason
    assert entry.distance < 8


def test_shared_connectivity(test_data_dir: Path) -> None:
    source = source_structure(test_data_dir)
    second = source[0].clone()
    second.num = 7
    source.add_model(second)

    def convert() -> tuple[set[tuple[int, int]], bool]:
        collector = ConversionReportCollector(source)
        cg = SimModel().get_coarse_grain_structure(source, collector)
        pdb = gemmi.read_pdb_string(
            coarse_structure_to_pdb_string(
                cg, "test", "SimRNA", "", SupportedFormats.CIF
            )
        )
        cif = gemmi.make_structure_from_block(
            gemmi.cif.read_string(
                coarse_structure_to_cif_string(cg, "SimRNA")
            ).sole_block()
        )
        assert len(pdb) == len(cif) == 2
        pairs = {(a, b) for a, bs in pdb.conect_map.items() for b in bs if a < b}
        assert len(cif.connections) == len(pairs)
        for group in pdb:
            serials = {atom.serial for chain in group for res in chain for atom in res}
            assert all(a in serials and b in serials for a, b in pairs)
        assert sum(map(len, pdb.conect_map.values())) == 2 * len(pairs)
        return pairs, collector.report.shared_connectivity_only

    original, warning = convert()
    assert original and not warning
    oxygen = source[1][0][2].find_atom("O3'", "A")
    assert oxygen is not None
    oxygen.pos = gemmi.Position(100, 0, 0)
    broken, warning = convert()
    assert warning
    assert broken < original
    assert len(original - broken) == 1

    del source[1][0][4]
    shortened, warning = convert()
    assert warning and shortened < broken
