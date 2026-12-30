from gemmi import Structure

from app.coarse_grain.models import CoarseGrainModelRegistry


def test_registered_models_produce_beads_without_changing_the_input(
    structure: Structure,
) -> None:
    original = structure.make_mmcif_document().as_string()
    assert CoarseGrainModelRegistry.registry
    for name in sorted(CoarseGrainModelRegistry.registry):
        model = CoarseGrainModelRegistry.get_model(name)()
        result = model.get_coarse_grain_structure(structure)

        assert len(result) == len(structure), name
        assert all(m.count_atom_sites() > 0 for m in result), name
        assert structure.make_mmcif_document().as_string() == original, name
