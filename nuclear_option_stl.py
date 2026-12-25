"""Export a stock Nuclear Option aircraft or weapon to a binary STL."""

import argparse
import os
import re
import struct
from pathlib import Path

import numpy as np
import UnityPy
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial.transform import Rotation
from UnityPy.helpers.MeshHelper import MeshHandler
from UnityPy.helpers.TypeTreeGenerator import TypeTreeGenerator


def steam_libraries():
    steam = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Steam"
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                steam = Path(winreg.QueryValueEx(key, "SteamPath")[0])
        except OSError:
            pass
    else:
        steam = Path.home() / ".steam/steam"
    yield steam
    vdf = steam / "steamapps/libraryfolders.vdf"
    if vdf.is_file():
        for path in re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8")):
            yield Path(path.replace("\\\\", "\\"))


def game_data(folder):
    roots = [folder] if folder else (
        lib / "steamapps/common/Nuclear Option" for lib in steam_libraries()
    )
    for root in roots:
        for data in (root / "NuclearOption_Data", root):
            if (data / "resources.assets").is_file() and (data / "Managed").is_dir():
                return data.resolve()
    raise ValueError("Nuclear Option not found. Pass --game with the game folder.")


def encyclopedia(data):
    env = UnityPy.load(str(data / "resources.assets"))
    env.typetree_generator = TypeTreeGenerator(env.file.unity_version)
    env.typetree_generator.load_local_dll_folder(str(data / "Managed"))
    for obj in env.objects:
        if obj.type.name != "MonoBehaviour" or obj.peek_name() != "Encyclopedia":
            continue
        if obj.parse_monobehaviour_head().m_Script.deref().peek_name() != "Encyclopedia":
            continue
        return obj.read()
    raise ValueError("No Encyclopedia in resources.assets. Check the game version.")


def roster(book):
    for category, entries in (("aircraft", book.aircraft), ("weapon", book.missiles)):
        for ref in entries:
            if ref.path_id:
                unit = ref.read()
                if unit.unitPrefab.path_id and unit.unitName.strip() != "???":
                    yield category, unit.jsonKey, unit.unitName.strip(), unit.unitPrefab
    for ref in book.weaponMounts:
        if ref.path_id:
            mount = ref.read()
            if mount.prefab.path_id and "pod" in mount.jsonKey.lower():
                yield "pod", mount.jsonKey, mount.mountName.strip(), mount.prefab


def active_nodes(root):
    pending = [root]
    while pending:
        obj = pending.pop().read()
        if not obj.m_IsActive:
            continue
        components = {}
        for entry in obj.m_Component:
            ref = entry.component
            if not ref.path_id:
                continue
            kind = ref.type.name
            if kind == "MonoBehaviour":
                script = ref.deref().parse_monobehaviour_head().m_Script
                if script.path_id and script.deref().peek_name() == "LandingGear":
                    components["LandingGear"] = ref
            else:
                components[kind] = ref
        node = components["Transform"]
        t = node.read()
        yield node.path_id, t, components
        pending.extend(child.read().m_GameObject for child in t.m_Children if child.path_id)


def flight_pose(nodes):
    """Collect references first: a gear leg can control doors on another branch."""
    hidden, gear, doors = set(), set(), {}
    for _, _, components in nodes:
        if "LODGroup" in components:
            levels = components["LODGroup"].read().m_LODs
            if levels:
                first = {r.renderer.path_id for r in levels[0].renderers}
                for level in levels[1:]:
                    hidden.update({r.renderer.path_id for r in level.renderers} - first)
        if "LandingGear" in components:
            leg = components["LandingGear"].read()
            gear.add(leg.gearHinge.path_id)
            for door in leg.gearDoors:
                a = door.closedAngle
                doors[door.transform.path_id] = Rotation.from_euler(
                    "zxy", [a.z, a.x, a.y], degrees=True
                )
    return hidden, gear, doors


def exterior_parts(prefab):
    nodes = list(active_nodes(prefab))
    hidden, gear, doors = flight_pose(nodes)
    matrices = {0: np.eye(4)}
    for key, t, components in nodes:
        if key in gear or t.m_Father.path_id not in matrices:
            continue
        p, q, s = t.m_LocalPosition, t.m_LocalRotation, t.m_LocalScale
        rotation = doors.get(key) or Rotation.from_quat([q.x, q.y, q.z, q.w])
        local = np.eye(4)
        local[:3, :3] = rotation.as_matrix() * [s.x, s.y, s.z]
        local[:3, 3] = [p.x, p.y, p.z]
        world = matrices[t.m_Father.path_id] @ local
        matrices[key] = world
        renderer = components.get("MeshRenderer")
        if not renderer or renderer.path_id in hidden or "MeshFilter" not in components:
            continue
        view = renderer.read()
        mesh = components["MeshFilter"].read().m_Mesh
        if view.m_Enabled and mesh.path_id:
            yield world, mesh.read(), view.m_Materials


NON_EXTERIOR = re.compile(
    r"colmesh|_lod[1-9]|afterburner|nozzle_glow|_int(erior)?(_|$)|ejectionseat|fixedseat|tacscreen",
    re.IGNORECASE,
)


def assemble(prefab):
    triangles = []
    for matrix, mesh, materials in exterior_parts(prefab):
        if NON_EXTERIOR.search(mesh.m_Name):
            continue
        reader = MeshHandler(mesh)
        reader.process()
        vertices = np.asarray(reader.m_Vertices) @ matrix[:3, :3].T + matrix[:3, 3]
        # Unity right/up/forward becomes STL right/forward/up. A reflected
        # child already reverses winding, cancelling the axis swap.
        vertices = vertices[:, [0, 2, 1]]
        order = [0, 2, 1] if np.linalg.det(matrix[:3, :3]) > 0 else [0, 1, 2]
        for i, faces in enumerate(reader.get_triangles()):
            if i < len(materials) and materials[i].path_id:
                material = materials[i].deref().peek_name()
                if material.lower().endswith(("glass_int", "tacscreendisplay")):
                    continue
            if faces:
                indices = np.asarray(faces) + mesh.m_SubMeshes[i].baseVertex
                triangles.append(vertices[indices[:, order]])
    if not triangles:
        raise ValueError("No active exterior meshes on this prefab.")
    return np.concatenate(triangles)


def size_model(triangles, length, scale):
    if length is not None:
        factor = length / np.ptp(triangles[:, :, 1])
    else:
        if not scale.startswith("1:") or float(scale[2:]) <= 0:
            raise ValueError("Use a positive scale such as 1:72.")
        factor = 1000 / float(scale[2:])
    if not np.isfinite(factor) or factor <= 0:
        raise ValueError("Scale and length must be positive.")
    triangles *= factor


def thicken_sheet(vertices, faces, thickness):
    part = vertices[faces]
    a, b, c = part.transpose(1, 0, 2)
    normals = np.cross(b - a, c - a)
    lengths = np.linalg.norm(normals, axis=1)
    largest = lengths.argmax()
    if lengths[largest] == 0:
        return part
    normal = normals[largest] / lengths[largest]
    # A single skin can bow slightly. Don't extrude a part that wraps
    # around or already has a separate underside.
    facing = normals @ normal
    flat = np.ptp(part @ normal) < 0.0001
    if not flat and np.any(facing < 0.95 * lengths):
        return part

    # A two-sided sheet can use different diagonals on the back. Keep one
    # side, offset both ways and join only edges used by one triangle.
    front = np.unique(faces[facing > 0], axis=0)
    edges = front[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2)
    _, first, counts = np.unique(np.sort(edges, axis=1), axis=0,
                                 return_index=True, return_counts=True)
    left, right = vertices[edges[first[counts == 1]]].transpose(1, 0, 2)
    offset = normal * (thickness / 2)
    return np.concatenate([
        vertices[front] + offset, vertices[front[:, ::-1]] - offset,
        np.stack([right + offset, left + offset, left - offset], axis=1),
        np.stack([right + offset, left - offset, right - offset], axis=1),
    ])


def thicken_sheets(triangles, thickness):
    if thickness == 0:
        return triangles
    # Group connected faces by position so texture seams don't split a part.
    vertices, ids = np.unique(triangles.reshape(-1, 3), axis=0, return_inverse=True)
    faces = ids.reshape(-1, 3)
    edges = (ids, faces[:, [1, 2, 0]].ravel())
    graph = coo_matrix((np.ones(ids.size), edges), shape=(len(vertices), len(vertices)))
    _, labels = connected_components(graph, directed=False)
    groups = labels[faces[:, 0]]
    parts = np.split(faces[groups.argsort()], np.cumsum(np.bincount(groups))[:-1])
    return np.concatenate([thicken_sheet(vertices, part, thickness) for part in parts])


def write_stl(path, triangles):
    records = np.zeros(len(triangles), dtype=[
        ("normal", "<f4", 3), ("vertices", "<f4", (3, 3)), ("attribute", "<u2")
    ])
    records["vertices"] = triangles
    a, b, c = records["vertices"].transpose(1, 0, 2)
    normals = np.cross(b - a, c - a)
    lengths = np.linalg.norm(normals, axis=1)
    valid = lengths > 0
    records["normal"][valid] = normals[valid] / lengths[valid, None]
    records = records[valid]
    if not len(records):
        raise ValueError("No non-degenerate triangles.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as out:
        out.write(struct.pack("<80sI", b"Nuclear Option", len(records)))
        out.write(records.tobytes())
    print(f"{path}: {len(records):,} triangles")


def choose_model(models, query):
    query = query.casefold()
    exact, partial = [], []
    for _, key, name, prefab in models:
        if query in (key.casefold(), name.casefold()):
            exact.append((key, name, prefab))
        elif query in name.casefold():
            partial.append((key, name, prefab))
    matches = exact or partial
    if len(matches) != 1:
        raise ValueError("Use a unique model name or key from 'list'.")
    return matches[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["list", "export"])
    parser.add_argument("name", nargs="?", help="Model key, display name or unique name fragment")
    parser.add_argument("--game", type=Path, help="Nuclear Option install folder")
    parser.add_argument("--output", type=Path, default=Path("output"), help="STL folder")
    parser.add_argument("--thickness", type=float, default=0.8,
                        help="Flat sheet thickness in mm (default 0.8, 0 for raw geometry)")
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--scale", default="1:72", help="Scale, e.g. 1:144 (default 1:72)")
    size.add_argument("--length", type=float, help="Overall fore-aft length in mm")
    args = parser.parse_args()
    if args.action == "export" and not args.name:
        parser.error("Choose a model with 'list', then pass its name after 'export'.")
    if not np.isfinite(args.thickness) or args.thickness < 0:
        parser.error("Thickness must be zero or positive.")

    data = game_data(args.game)
    models = roster(encyclopedia(data))
    if args.action == "list":
        for category, key, name, _ in models:
            print(f"{category:9} {key:30} {name}")
        return

    key, name, prefab = choose_model(models, args.name)
    filename = re.sub(r"[^a-zA-Z0-9_.-]", "_", key) + ".stl"
    path = args.output.resolve() / filename
    if path.is_relative_to(data.parent):
        parser.error("Choose an output folder outside the game installation.")
    if path.exists():
        parser.error(f"{path} already exists. Choose another --output folder.")

    triangles = assemble(prefab)
    size_model(triangles, args.length, args.scale)
    triangles = thicken_sheets(triangles, args.thickness)
    triangles[:, :, 2] -= triangles[:, :, 2].min()
    width, length, height = np.ptp(triangles, axis=(0, 1))
    print(f"{name}: {width:.2f} wide x {length:.2f} long x {height:.2f} high (mm)")
    write_stl(path, triangles)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        raise SystemExit(str(error))
