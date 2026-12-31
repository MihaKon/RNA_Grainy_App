from __future__ import annotations

import copy
import json
import logging
import pathlib
from abc import ABC, abstractmethod
from collections.abc import Callable

from gemmi import (
    Asu,
    Atom,
    Chain,
    Connection,
    ConnectionList,
    ConnectionType,
    Element,
    EntityType,
    Position,
    Residue,
    Structure,
)

from app.coarse_grain.geometry import (
    InvalidBeadGeometry,
    calculate_center_of_mass,
    calculate_geometric_center,
    calculate_spqr_positions,
)
from app.coarse_grain.report import ConversionReportCollector, ResidueConversion
from app.coarse_grain.residue_fixer import (
    add_estimated_atoms,
    estimate_missing_atom_positions,
    load_template,
)
from app.coarse_grain.residues import (
    PHOSPHATE_ATOMS,
    check_residue_completeness,
    get_required_atoms,
    normalize_atom_name,
)
from app.exceptions import InvalidModelParametersError, ModelLoadingError
from app.settings import COARSE_GRAIN_MODELS_DIR

logger = logging.getLogger(__name__)

ModifiedResidueKey = tuple[str, str, str]  # chain, seqid, residue name
EMPTY_ALTLOC = "\x00"
PRIMARY_ATOM_ALTLOC = "A"
MAX_INTER_RESIDUE_DISTANCE = 8.0


class CoarseGrainModelRegistry:
    """
    Singleton registry to store RNA model classes.
    """

    registry: dict[str, type[BaseCoarseGrainModel]] = {}

    @classmethod
    def register(
        cls, model_cls: type[BaseCoarseGrainModel]
    ) -> type[BaseCoarseGrainModel]:
        cls.registry[model_cls.__name__] = model_cls
        return model_cls

    @classmethod
    def get_model(cls, class_name: str) -> type[BaseCoarseGrainModel]:
        if class_name not in cls.registry:
            available = list(cls.registry.keys())
            raise ModelLoadingError(
                f"Model '{class_name}' not found. Available models: {available}"
            )

        return cls.registry[class_name]


class BaseCoarseGrainModel(ABC):
    name_verbose: str
    JSON_model_file: pathlib.Path
    _cached_model_data: dict | None = None
    _cached_nucleotide_config: dict | None = None

    DEFAULT_INTER_TAIL = "A2"
    DEFAULT_INTER_HEAD = "A1"

    def read_json_model(self) -> dict | None:
        if self._cached_model_data is None:
            if not self.JSON_model_file or not self.JSON_model_file.exists():
                raise FileNotFoundError(f"Model file not found: {self.JSON_model_file}")

            with open(self.JSON_model_file, encoding="utf-8") as f:
                self._cached_model_data = json.load(f)

        return self._cached_model_data

    @property
    def config(self) -> dict:
        config = self.read_json_model()
        if not config:
            raise InvalidModelParametersError("Configuration is missing.")
        return config

    @property
    def nucleotides_config(self) -> dict:
        if self._cached_nucleotide_config is None:
            self._cached_nucleotide_config = self._build_nucleotide_config()
            for res in self._cached_nucleotide_config.keys():
                self._cached_nucleotide_config[res]["allowed_atoms"] = list(
                    self._cached_nucleotide_config[res]["bead_names"].values()
                )
        return self._cached_nucleotide_config

    def _build_nucleotide_config(self) -> dict:
        nucleotides_map = {}
        for res in self.config["default_mapping"]["residues"]:
            nucleotides_map[res] = copy.deepcopy(
                self.config["default_mapping"]["config"]
            )

        if self.config.get("mapping") is not None:
            for map in self.config["mapping"]:
                for res in map["residues"]:
                    for config_name, config_values in map["config"].items():
                        for k, v in config_values.items():
                            nucleotides_map[res][config_name][k] = v
        return nucleotides_map

    @property
    def connectivity_rules(self) -> tuple[list, dict]:
        conn = self.config.get("connectivity")
        if not conn:
            raise InvalidModelParametersError(
                "Configuration missing required 'connectivity' section"
            )

        intra = conn.get("intra_residue", [])
        inter_config = conn.get("inter_residue", [])

        inter_rule = {"tail": self.DEFAULT_INTER_TAIL, "head": self.DEFAULT_INTER_HEAD}

        if inter_config:
            rule_data = inter_config[0]
            inter_rule["tail"] = rule_data.get("source", self.DEFAULT_INTER_TAIL)
            inter_rule["head"] = rule_data.get("target", self.DEFAULT_INTER_HEAD)

        return intra, inter_rule

    def get_coarse_grain_structure(
        self,
        original_structure: Structure,
        report: ConversionReportCollector | None = None,
    ) -> Structure:
        coarse_structure = original_structure.clone()
        coarse_structure.connections = ConnectionList()
        coarse_structure.clear_conect()

        coarse_structure.setup_entities()
        coarse_structure.assign_label_seq_id(force=True)
        self._handle_modified_residues_as_their_parents(coarse_structure)

        self._filter_atoms(coarse_structure, report)
        self._rebuild_connectivity(coarse_structure, report)
        self._rebuild_polymer_metadata(coarse_structure)

        return coarse_structure

    def _get_bead_name_for_bead_id(self, res_name: str, bead_id: str) -> str:
        try:
            return self.nucleotides_config[res_name]["bead_names"][bead_id]
        except KeyError:
            raise InvalidModelParametersError(
                f"Bead ID '{bead_id}' not found for residue '{res_name}' in model '{self.name_verbose}'."
            )

    def _should_keep_residue(self, residue: Residue) -> bool:
        return (
            residue.name in list(self.nucleotides_config.keys())
            and residue.entity_type != EntityType.NonPolymer
        )

    def _filter_atoms(
        self, structure: Structure, report: ConversionReportCollector | None = None
    ) -> None:
        for model in structure:
            for chain in model:
                first_residue_id = next(
                    (
                        i
                        for i, residue in enumerate(chain)
                        if self._should_keep_residue(residue)
                    ),
                    None,
                )
                for res_id in range(len(chain) - 1, -1, -1):
                    res = chain[res_id]

                    if not self._should_keep_residue(res):
                        del chain[res_id]
                        continue

                    entry = report.start(model.num, chain.name, res) if report else None
                    self._filter_alternate_conformations(res)

                    required_atoms = set(
                        self.nucleotides_config[res.name]["allowed_atoms"]
                    )

                    if not self._reconstruct_missing_atoms(
                        res,
                        required_atoms,
                        is_first_residue=res_id == first_residue_id,
                        report_entry=entry,
                    ):
                        if report and entry:
                            report.finish(
                                entry,
                                res,
                                self.nucleotides_config[res.name]["allowed_atoms"],
                                skipped=True,
                            )
                        del chain[res_id]
                        continue

                    self._filter_residue_atoms(
                        res,
                        self.nucleotides_config[res.name]["allowed_atoms"],
                    )
                    if report and entry:
                        report.finish(
                            entry,
                            res,
                            self.nucleotides_config[res.name]["allowed_atoms"],
                        )

        structure.remove_empty_chains()
        structure.assign_serial_numbers(numbered_ter=False)

    def _filter_alternate_conformations(self, residue: Residue) -> None:
        for atom_id in range(len(residue) - 1, -1, -1):
            if (
                residue[atom_id].altloc != EMPTY_ALTLOC
                and residue[atom_id].altloc != PRIMARY_ATOM_ALTLOC
            ):
                del residue[atom_id]
                continue
            residue[atom_id].altloc = EMPTY_ALTLOC

    def _filter_residue_atoms(
        self, residue: Residue, allowed_atom_names: list[str]
    ) -> None:
        keep_set = set(allowed_atom_names)
        for atom_id in range(len(residue) - 1, -1, -1):
            if residue[atom_id].name not in keep_set:
                del residue[atom_id]

    def _rebuild_connectivity(
        self, structure: Structure, report: ConversionReportCollector | None = None
    ) -> None:
        intra_rules, inter_rule = self.connectivity_rules

        for model in structure:
            for chain in model:
                self._connect_chain_residues(
                    structure,
                    chain,
                    intra_rules,
                    inter_rule,
                    report=report,
                    model_number=model.num,
                )

        for number, connection in enumerate(structure.connections, start=1):
            connection.name = f"{number}"

    def _are_residues_consecutive(
        self, prev_res: Residue | None, res: Residue | None
    ) -> bool:
        return (
            res is not None
            and prev_res is not None
            and prev_res.label_seq is not None
            and res.label_seq is not None
            and res.label_seq == prev_res.label_seq + 1
        )

    def _connect_chain_residues(
        self,
        structure: Structure,
        chain: Chain,
        intra_rules: list,
        inter_rule: dict,
        *,
        report: ConversionReportCollector | None = None,
        model_number: int = 1,
    ) -> None:
        prev_res = None

        for res in chain:
            if not self._should_keep_residue(res):
                prev_res = None
                continue

            if intra_rules:
                self._add_intra_residue_connections(
                    structure, res, intra_rules, chain.name
                )

            if (
                prev_res is not None
                and self._are_residues_consecutive(prev_res, res)
                and inter_rule.get("tail")
                and inter_rule.get("head")
            ):
                self._add_inter_residue_connection(
                    structure,
                    prev_res,
                    res,
                    inter_rule,
                    chain.name,
                    report=report,
                    model_number=model_number,
                )

            prev_res = res

    def _add_intra_residue_connections(
        self, structure: Structure, res: Residue, intra_rules: list, chain_name: str
    ) -> None:
        current_atoms = {atom.name: atom for atom in res}

        for bead_a, bead_b in intra_rules:
            atom_a_name = self._get_bead_name_for_bead_id(res.name, bead_a)
            atom_b_name = self._get_bead_name_for_bead_id(res.name, bead_b)
            if atom_a_name in current_atoms and atom_b_name in current_atoms:
                conn = self._create_connection(
                    res,
                    current_atoms[atom_a_name],
                    res,
                    current_atoms[atom_b_name],
                    chain_name,
                    True,
                )
                structure.connections.append(conn)
                structure.add_conect(
                    current_atoms[atom_a_name].serial,
                    current_atoms[atom_b_name].serial,
                    order=1,
                )
                continue

    def _add_inter_residue_connection(
        self,
        structure: Structure,
        prev_res: Residue,
        curr_res: Residue,
        inter_rule: dict[str, str],
        chain_name: str,
        *,
        report: ConversionReportCollector | None = None,
        model_number: int = 1,
    ) -> None:
        tail_atom_name = self._get_bead_name_for_bead_id(
            prev_res.name, inter_rule["tail"]
        )
        head_atom_name = self._get_bead_name_for_bead_id(
            curr_res.name, inter_rule["head"]
        )

        tail_atom = next((a for a in prev_res if a.name == tail_atom_name), None)
        head_atom = next((a for a in curr_res if a.name == head_atom_name), None)

        if tail_atom is None or head_atom is None:
            return

        distance = tail_atom.pos.dist(head_atom.pos)
        if distance <= MAX_INTER_RESIDUE_DISTANCE:
            conn = self._create_connection(
                prev_res, tail_atom, curr_res, head_atom, chain_name
            )
            structure.connections.append(conn)
            structure.add_conect(tail_atom.serial, head_atom.serial, order=1)
        elif report is not None and distance > MAX_INTER_RESIDUE_DISTANCE:
            report.record_skipped_connection(
                model_number,
                chain_name,
                prev_res,
                curr_res,
                tail_atom_name,
                head_atom_name,
                distance,
            )

    def _create_connection(
        self,
        res1: Residue,
        atom1: Atom,
        res2: Residue,
        atom2: Atom,
        chain_name: str,
        is_intra: bool = False,
    ) -> Connection:
        conn = Connection()
        conn.type = ConnectionType.Covale
        conn.partner1.atom_name = atom1.name
        conn.partner1.chain_name = chain_name
        conn.partner1.res_id.name = res1.name
        conn.partner1.res_id.segment = res1.segment
        conn.partner1.res_id.seqid = res1.seqid

        conn.partner2.atom_name = atom2.name
        conn.partner2.chain_name = chain_name
        conn.partner2.res_id.name = res2.name
        conn.partner2.res_id.segment = res2.segment
        conn.partner2.res_id.seqid = res2.seqid

        if is_intra:
            conn.asu = Asu.Same

        return conn

    def _rebuild_polymer_metadata(self, structure: Structure) -> None:
        structure.entities.clear()
        structure.setup_entities()

        for chain in structure[0]:
            polymer = chain.get_polymer()
            if polymer:
                entity = structure.get_entity_of(polymer)
                entity.full_sequence = polymer.extract_sequence()

        for model in structure:
            for chain in model:
                for residue in chain:
                    residue.label_seq = None

        structure.assign_label_seq_id(force=True)

    def _get_modified_residue_parents(
        self,
        structure: Structure,
    ) -> dict[ModifiedResidueKey, str]:
        modified_residue_parents: dict[ModifiedResidueKey, str] = {}

        for modification in structure.mod_residues:
            if modification.parent_comp_id not in self.nucleotides_config:
                continue

            key = (
                modification.chain_name,
                str(modification.res_id.seqid),
                modification.res_id.name,
            )
            modified_residue_parents[key] = modification.parent_comp_id

        return modified_residue_parents

    def _handle_modified_residues_as_their_parents(self, structure: Structure) -> None:
        modified_residue_parents = self._get_modified_residue_parents(structure)

        for model in structure:
            for chain in model:
                for residue in chain:
                    parent_name = modified_residue_parents.get(
                        (
                            chain.name,
                            str(residue.seqid),
                            residue.name,
                        )
                    )

                    if (
                        parent_name is not None
                        and residue.entity_type != EntityType.NonPolymer
                    ):
                        residue.name = parent_name
                        residue.het_flag = "A"

    def _reconstruct_missing_atoms(
        self,
        res: Residue,
        required_atoms: set[str],
        is_first_residue: bool,
        report_entry: ResidueConversion | None = None,
    ) -> bool:
        missing_atoms = check_residue_completeness(
            res,
            required_atoms,
            is_first_residue=is_first_residue,
        )
        if report_entry is not None:
            report_entry.missing_atoms = sorted(missing_atoms)
            report_entry.terminal_phosphate_absent = (
                is_first_residue
                and PHOSPHATE_ATOMS.isdisjoint(
                    normalize_atom_name(atom.name) for atom in res
                )
            )

        if not missing_atoms:
            return True

        template = load_template(res.name)

        estimation = estimate_missing_atom_positions(
            res,
            missing_atoms,
            template,
        )

        if estimation.failures:
            if report_entry is not None:
                report_entry.failures = estimation.failures
            logger.warning(
                "Skipping residue %s: %s",
                res.seqid,
                estimation.failures,
            )
            return False

        add_estimated_atoms(
            res,
            template,
            estimation.positions,
        )
        if report_entry is not None:
            report_entry.estimated_atoms = sorted(estimation.positions)
        return True


class CalculateBeadModel(BaseCoarseGrainModel):
    @property
    @abstractmethod
    def center_calculator(self) -> Callable[[Residue, list[str]], Position | None]:
        """Return the function used to calculate bead center positions."""
        ...

    def _filter_atoms(
        self, structure: Structure, report: ConversionReportCollector | None = None
    ) -> None:
        for model in structure:
            for chain in model:
                first_residue_id = next(
                    (
                        i
                        for i, residue in enumerate(chain)
                        if self._should_keep_residue(residue)
                    ),
                    None,
                )

                for res_id in range(len(chain) - 1, -1, -1):
                    res = chain[res_id]

                    if not self._should_keep_residue(res):
                        del chain[res_id]
                        continue

                    entry = report.start(model.num, chain.name, res) if report else None
                    self._filter_alternate_conformations(res)
                    required_atoms = get_required_atoms(
                        res.name,
                        self.nucleotides_config[res.name]["atom_centers"].values(),
                    )

                    converted = self._reconstruct_missing_atoms(
                        res,
                        required_atoms,
                        is_first_residue=res_id == first_residue_id,
                        report_entry=entry,
                    )
                    if converted:
                        try:
                            self._get_residue_with_beads(res)
                        except InvalidBeadGeometry as exc:
                            converted = False
                            if entry:
                                entry.failures["geometry"] = str(exc)
                    if report and entry:
                        report.finish(
                            entry,
                            res,
                            list(
                                self.nucleotides_config[res.name]["bead_names"].values()
                            ),
                            skipped=not converted,
                        )
                    if not converted:
                        del chain[res_id]

        structure.remove_empty_chains()
        structure.assign_serial_numbers(numbered_ter=True)

    def _get_residue_with_beads(self, res: Residue) -> Residue:
        res_clone = res.clone()

        for i in range(len(res) - 1, -1, -1):
            del res[i]

        for bead_id, atom_name in self.nucleotides_config[res.name][
            "bead_names"
        ].items():
            atoms = self._get_atoms_for_bead(bead_id, res_clone)
            if not atoms:
                continue

            new_pos = self.center_calculator(res_clone, atoms)
            if new_pos:
                new_atom = Atom()
                new_atom.pos = new_pos
                new_atom.name = atom_name
                new_atom.element = Element("C")
                res.add_atom(new_atom)
        return res_clone

    def _get_atoms_for_bead(self, bead_id: str, residue: Residue) -> list[str]:
        return self.nucleotides_config[residue.name]["atom_centers"][bead_id]


class GeometricCenterModel(CalculateBeadModel):
    """Model that calculates bead positions using geometric center of atoms."""

    @property
    def center_calculator(self) -> Callable[[Residue, list[str]], Position | None]:
        return calculate_geometric_center


class MassCenterModel(CalculateBeadModel):
    @property
    def center_calculator(self) -> Callable[[Residue, list[str]], Position | None]:
        return calculate_center_of_mass


class DynamicCoarseGrainModel(CalculateBeadModel):
    """
    Model that builds itself from a runtime dictionary configuration,
    supporting mixed strategies per bead.
    """

    name_verbose: str
    DEFAULT_INTER_TAIL: str | None = None  # type: ignore
    DEFAULT_INTER_HEAD: str | None = None  # type: ignore

    def __init__(self, config_data: dict):
        self._cached_model_data = config_data
        self.JSON_model_file = pathlib.Path()
        self.name_verbose = self.config["model_name"]

    def read_json_model(self) -> dict | None:
        return self._cached_model_data

    @property
    def center_calculator(self) -> Callable[[Residue, list[str]], Position | None]:
        return calculate_geometric_center

    def _get_residue_with_beads(self, res: Residue) -> Residue:
        """
        Overrides the base method to handle mixed strategies for a single residue.
        """
        res_clone = res.clone()

        for i in range(len(res) - 1, -1, -1):
            del res[i]

        config = self.nucleotides_config[res.name]
        strategies = config.get("strategies", {})

        for bead_id, atom_name in config["bead_names"].items():
            atoms = self._get_atoms_for_bead(bead_id, res_clone)

            if not atoms:
                continue

            strategy = strategies.get(bead_id, "direct")

            if strategy == "direct":
                atom_name_to_find = atoms[0]
                original_atom = next(
                    (a for a in res_clone if a.name == atom_name_to_find), None
                )

                if original_atom:
                    new_atom = original_atom.clone()
                    new_atom.name = atom_name
                    res.add_atom(new_atom)

            elif strategy in ["geometric_center", "center_of_mass"]:
                if strategy == "center_of_mass":
                    func = calculate_center_of_mass
                else:
                    func = calculate_geometric_center

                new_pos = func(res_clone, atoms)

                if new_pos:
                    new_atom = Atom()
                    new_atom.pos = new_pos
                    new_atom.name = atom_name
                    new_atom.element = Element("C")
                    res.add_atom(new_atom)
        return res_clone


@CoarseGrainModelRegistry.register
class SimModel(BaseCoarseGrainModel):
    name_verbose: str = "SimRNA"
    JSON_model_file: pathlib.Path = COARSE_GRAIN_MODELS_DIR / "simrna.json"


@CoarseGrainModelRegistry.register
class SPQRModel(GeometricCenterModel):
    name_verbose = "SPQR"
    JSON_model_file = COARSE_GRAIN_MODELS_DIR / "spqr.json"

    def _get_residue_with_beads(self, res: Residue) -> Residue:
        config = self.nucleotides_config[res.name]
        center = self.center_calculator(res, config["atom_centers"]["A3"])
        if center is None:
            raise InvalidBeadGeometry("Cannot determine the center of the base.")
        positions = calculate_spqr_positions(res, center)
        original = res.clone()
        for i in reversed(range(len(res))):
            del res[i]
        for name in config["bead_names"].values():
            if name not in positions:
                continue
            atom = Atom()
            atom.name = name
            atom.element = Element("P" if name == "PHOS" else "C")
            atom.pos = positions[name]
            res.add_atom(atom)
        return original


@CoarseGrainModelRegistry.register
class NASTModel(BaseCoarseGrainModel):
    name_verbose: str = "NAST"
    JSON_model_file: pathlib.Path = COARSE_GRAIN_MODELS_DIR / "nast.json"


@CoarseGrainModelRegistry.register
class YUPModel(BaseCoarseGrainModel):
    name_verbose: str = "YUP"
    JSON_model_file: pathlib.Path = COARSE_GRAIN_MODELS_DIR / "yup.json"


@CoarseGrainModelRegistry.register
class RNAJPModel(BaseCoarseGrainModel):
    name_verbose: str = "RNA-JP"
    JSON_model_file: pathlib.Path = COARSE_GRAIN_MODELS_DIR / "rnajp.json"


@CoarseGrainModelRegistry.register
class FebModel(BaseCoarseGrainModel):
    name_verbose: str = "FebRNA"
    JSON_model_file: pathlib.Path = COARSE_GRAIN_MODELS_DIR / "feb_rna.json"


@CoarseGrainModelRegistry.register
class VFoldModel(BaseCoarseGrainModel):
    name_verbose: str = "VFold"
    JSON_model_file: pathlib.Path = COARSE_GRAIN_MODELS_DIR / "v_fold.json"


@CoarseGrainModelRegistry.register
class Nares2PModel(GeometricCenterModel):
    name_verbose: str = "Nares-2P"
    JSON_model_file: pathlib.Path = COARSE_GRAIN_MODELS_DIR / "nares.json"

    def _calculate_inter_p_bead_position(
        self, curr_res: Residue, prev_res: Residue
    ) -> None:
        atom_id_to_alter = None
        curr_res_sugar_id = None
        prev_res_sugar_id = None
        for atom_id in range(len(curr_res)):
            if curr_res[atom_id].name == "P":
                atom_id_to_alter = atom_id
            elif curr_res[atom_id].name == "S":
                curr_res_sugar_id = atom_id

        for atom_id in range(len(prev_res)):
            if prev_res[atom_id].name == "S":
                prev_res_sugar_id = atom_id

        if (
            atom_id_to_alter is None
            or curr_res_sugar_id is None
            or prev_res_sugar_id is None
        ):
            return

        curr_res[atom_id_to_alter].pos = calculate_geometric_center(
            [curr_res[curr_res_sugar_id], prev_res[prev_res_sugar_id]],
            [curr_res[curr_res_sugar_id].name, prev_res[prev_res_sugar_id].name],
        )  # type: ignore

    def _add_inter_residue_connection(
        self,
        structure: Structure,
        prev_res: Residue,
        curr_res: Residue,
        inter_rule: dict[str, str],
        chain_name: str,
        *,
        report: ConversionReportCollector | None = None,
        model_number: int = 1,
    ) -> None:
        self._calculate_inter_p_bead_position(curr_res, prev_res)
        super()._add_inter_residue_connection(
            structure,
            prev_res,
            curr_res,
            inter_rule,
            chain_name,
            report=report,
            model_number=model_number,
        )


@CoarseGrainModelRegistry.register
class TopRNAModel(GeometricCenterModel):
    name_verbose: str = "TopRNA"
    JSON_model_file: pathlib.Path = COARSE_GRAIN_MODELS_DIR / "toprna.json"


@CoarseGrainModelRegistry.register
class IFoldRNAModel(MassCenterModel):
    name_verbose: str = "iFoldRNA"
    JSON_model_file: pathlib.Path = COARSE_GRAIN_MODELS_DIR / "ifoldrna.json"


@CoarseGrainModelRegistry.register
class IsRNAOneModel(MassCenterModel):
    name_verbose: str = "isRNA1"
    JSON_model_file: pathlib.Path = COARSE_GRAIN_MODELS_DIR / "is_rna_one.json"

    def get_intra_rules(self, residue_name: str) -> list[list[str]]:
        if residue_name in ["A", "G"]:
            return self.config["connectivity"]["intra_residue"]["purine"]
        return self.config["connectivity"]["intra_residue"]["pyrimidine"]

    def _add_intra_residue_connections(
        self,
        structure: Structure,
        res: Residue,
        intra_rules: list[str],
        chain_name: str,
    ) -> None:
        current_atoms = {atom.name: atom for atom in res}

        for bead_a, bead_b in self.get_intra_rules(res.name):
            atom_a_name = self._get_bead_name_for_bead_id(res.name, bead_a)
            atom_b_name = self._get_bead_name_for_bead_id(res.name, bead_b)
            if atom_a_name in current_atoms and atom_b_name in current_atoms:
                conn = self._create_connection(
                    res,
                    current_atoms[atom_a_name],
                    res,
                    current_atoms[atom_b_name],
                    chain_name,
                    True,
                )
                structure.connections.append(conn)
                structure.add_conect(
                    current_atoms[atom_a_name].serial,
                    current_atoms[atom_b_name].serial,
                    order=1,
                )


@CoarseGrainModelRegistry.register
class IsRNATwoModel(MassCenterModel):
    name_verbose: str = "isRNA2"
    JSON_model_file: pathlib.Path = COARSE_GRAIN_MODELS_DIR / "is_rna_two.json"


@CoarseGrainModelRegistry.register
class HireModel(MassCenterModel):
    name_verbose: str = "HiRE-RNA"
    JSON_model_file: pathlib.Path = COARSE_GRAIN_MODELS_DIR / "hire_rna.json"

    def get_intra_rules(self, residue_name: str) -> list[list[str]]:
        if residue_name in ["A", "G"]:
            return self.config["connectivity"]["intra_residue"]["purine"]
        return self.config["connectivity"]["intra_residue"]["pyrimidine"]

    def _add_intra_residue_connections(
        self,
        structure: Structure,
        res: Residue,
        intra_rules: list[str],
        chain_name: str,
    ) -> None:
        current_atoms = {atom.name: atom for atom in res}

        for bead_a, bead_b in self.get_intra_rules(res.name):
            atom_a_name = self._get_bead_name_for_bead_id(res.name, bead_a)
            atom_b_name = self._get_bead_name_for_bead_id(res.name, bead_b)
            if atom_a_name in current_atoms and atom_b_name in current_atoms:
                conn = self._create_connection(
                    res,
                    current_atoms[atom_a_name],
                    res,
                    current_atoms[atom_b_name],
                    chain_name,
                    True,
                )
                structure.connections.append(conn)
                structure.add_conect(
                    current_atoms[atom_a_name].serial,
                    current_atoms[atom_b_name].serial,
                    order=1,
                )
