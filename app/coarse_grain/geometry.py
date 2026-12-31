from collections.abc import Iterable
from math import degrees, isfinite

from gemmi import Atom, Position, Residue, Vec3, calculate_dihedral


class InvalidBeadGeometry(ValueError):
    pass


def _unit(vector: Vec3) -> Vec3:
    length = vector.length()
    if not isfinite(length) or length < 1e-8:
        raise InvalidBeadGeometry("Cannot determine the orientation of the base.")
    return vector.normalized()


def _scale(vector: Vec3, factor: float) -> Vec3:
    return Vec3(vector.x * factor, vector.y * factor, vector.z * factor)


def calculate_spqr_positions(residue: Residue, center: Position) -> dict[str, Position]:
    purine = residue.name in ("A", "G")
    atoms: dict[str, Position] = {}
    for atom in residue:
        if atom.name in atoms and atom.name in {
            "P",
            "C2",
            "C4",
            "C6",
            "C1'",
            "O4'",
            "N9",
        }:
            raise InvalidBeadGeometry(f"Ambiguous source atom {atom.name}.")
        atoms[atom.name] = atom.pos

    origin = Vec3(center.x, center.y, center.z)
    x = _unit(Vec3(*atoms["C2"].tolist()) - origin)
    direction = Vec3(*atoms["C6" if purine else "C4"].tolist()) - origin
    y = _unit(direction - _scale(x, x.dot(direction)))
    z = x.cross(y)

    # Sugar offsets in the base frame from SPQR's pdb2spqr.py.
    if purine:
        chi = degrees(
            calculate_dihedral(atoms["O4'"], atoms["C1'"], atoms["N9"], atoms["C4"])
        )
        if not isfinite(chi):
            raise InvalidBeadGeometry("Cannot determine the glycosidic torsion angle.")
        if 35 <= chi <= 145:
            u, v, w = -0.0632599, -4.345263, 0.0595195
        else:
            u, v, w = -1.56584, -4.8467, 0.709821
    else:
        u, v, w = 1.05136, -3.42329, 0.652454

    sugar = origin + _scale(x, u) + _scale(y, v) + _scale(z, w)
    sites = {
        "BASE": center,
        "XVEC": Position(*(origin + x).tolist()),
        "YVEC": Position(*(origin + y).tolist()),
        "SUGR": Position(*sugar.tolist()),
    }
    if "P" in atoms:
        sites["PHOS"] = Position(*atoms["P"].tolist())
    return sites


def calculate_center_of_mass(
    residue: Iterable[Atom], atom_names: list[str]
) -> Position | None:
    total_mass = 0.0
    x, y, z = 0.0, 0.0, 0.0

    for atom in residue:
        if atom.name in atom_names:
            mass = atom.element.weight
            x += atom.pos.x * mass
            y += atom.pos.y * mass
            z += atom.pos.z * mass
            total_mass += mass

    if total_mass == 0:
        return None

    return Position(x / total_mass, y / total_mass, z / total_mass)


def calculate_geometric_center(
    residue: Iterable[Atom], atom_names: list[str]
) -> Position | None:
    count = 0.0
    x, y, z = 0.0, 0.0, 0.0

    for atom in residue:
        if atom.name in atom_names:
            x += atom.pos.x
            y += atom.pos.y
            z += atom.pos.z
            count += 1.0

    if count == 0:
        return None

    return Position(x / count, y / count, z / count)
