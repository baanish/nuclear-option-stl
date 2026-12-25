"""Export Nuclear Option aircraft and weapons as binary STLs."""

import argparse
import os
import re
from pathlib import Path

import numpy as np
import UnityPy
from meshlib import mrmeshpy as mr, mrmeshnumpy as mesh_numpy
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
    raise ValueError("Nuclear Option not found. Pass the game folder as the first argument.")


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
                    yield category, unit.jsonKey, unit.unitName.strip(), unit
    for ref in book.weaponMounts:
        if ref.path_id:
            mount = ref.read()
            if mount.prefab.path_id and "pod" in mount.jsonKey.lower():
                yield "pod", mount.jsonKey, mount.mountName.strip(), mount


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
                if script.path_id:
                    name = script.deref().peek_name()
                    if name in ("LandingGear", "WeaponManager"):
                        components[name] = ref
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


def pylon_loadout(nodes, defaults):
    stations = next(c["WeaponManager"].read().hardpointSets
                    for _, _, c in nodes if "WeaponManager" in c)
    stores, pylons = {}, {}
    for i, station in enumerate(stations):
        if "pylon" not in station.name.lower():
            continue
        mount = defaults[i].WeaponMount if i < len(defaults) else None
        for point in station.hardpoints:
            for option in point.pylonOptions:
                pylons[option.renderer.path_id] = point.transform.path_id
            if mount and mount.path_id:
                stores[point.transform.path_id] = mount.read().prefab
    return stores, pylons


def exterior_parts(nodes, stores, pylons, parent=None):
    hidden, gear, doors = flight_pose(nodes)
    matrices = {0: np.eye(4) if parent is None else parent}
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
        if key in stores:
            yield from exterior_parts(list(active_nodes(stores[key])), {}, {}, parent=world)
        renderer = components.get("MeshRenderer")
        if not renderer or renderer.path_id in hidden or "MeshFilter" not in components:
            continue
        view = renderer.read()
        mesh = components["MeshFilter"].read().m_Mesh
        visible = pylons[renderer.path_id] in stores if renderer.path_id in pylons else view.m_Enabled
        if visible and mesh.path_id:
            yield world, mesh.read(), view.m_Materials


NON_EXTERIOR = re.compile(
    r"colmesh|_lod[1-9]|afterburner|nozzle_glow|_int(erior)?(_|$)|ejectionseat|fixedseat|tacscreen",
    re.IGNORECASE,
)


def assemble(parts):
    triangles = []
    for matrix, mesh, materials in parts:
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


def variants(category, unit):
    prefab = unit.prefab if category == "pod" else unit.unitPrefab
    nodes = list(active_nodes(prefab))
    stores, pylons = {}, {}
    if category == "aircraft":
        defaults = unit.aircraftParameters.read().DefaultPlayerLoadout._mounts
        stores, pylons = pylon_loadout(nodes, defaults)
    yield "clean", exterior_parts(nodes, {}, pylons)
    if stores:
        yield "loaded", exterior_parts(nodes, stores, pylons)


def outer_shell(shells):
    outside = mr.FaceBitSet()
    mr.MeshComponents.getLargestComponentVolume(
        shells, selection=mr.MeshComponents.VolumeSelection.Positive, largestComponent=outside
    )
    return shells.cloneRegion(outside)


def solid_surface(mesh, thickness):
    # Distance to either side of a triangle works even on open or reversed skins.
    # Bound the grid resolution for very large scale models.
    size = mesh.computeBoundingBox().size()
    settings = mr.OffsetParameters()
    settings.signDetectionMode = mr.SignDetectionMode.Unsigned
    settings.voxelSize = max(max(size.x, size.y, size.z) / 1050, min(0.2, thickness / 4))
    radius = max(thickness / 2, 1.5 * settings.voxelSize)
    solid = outer_shell(mr.offsetMesh(mesh, radius, settings))
    simplify = mr.DecimateSettings()
    simplify.maxError = settings.voxelSize * 0.15
    simplify.subdivideParts = 8
    mr.decimateMesh(solid, simplify)
    return solid


def cylinder(radius, height, x, y, z):
    mesh = mr.makeCylinder(radius, height, 48)
    mesh.transform(mr.AffineXf3f.translation(mr.Vector3f(x, y, z)))
    return mesh


def combine(a, b, operation=mr.BooleanOperation.Union):
    result = mr.boolean(a, b, operation)
    if not result.valid():
        raise ValueError(result.errorString)
    return result.mesh


def stand():
    foot = cylinder(32, 3, 0, 0, 0)
    stem = cylinder(4.25, 40, 0, 0, 2)
    peg = cylinder(2, 6.5, 0, 0, 41)
    return combine(combine(foot, stem), peg)


def display_model(mesh):
    x = mesh.computeBoundingBox().center().x
    y = mesh.findCenterFromFaces().y
    ray = mr.Line3f(mr.Vector3f(x, y, -1), mr.Vector3f(0, 0, 1))
    hit = mr.rayMeshIntersect(mesh, ray)
    if not hit:
        raise ValueError("No underside at the stand position.")
    underside = hit.distanceAlongLine - 1
    z = min(underside - 7, -1)
    boss = cylinder(4.25, underside - z + 2, x, y, z)
    socket = cylinder(2.25, 7, x, y, z - 1)
    return combine(combine(mesh, boss), socket, mr.BooleanOperation.DifferenceAB)


def one_solid(mesh):
    return (mesh.topology.isClosed() and mesh.volume() > 0
            and mr.MeshComponents.getNumComponents(mesh) == 1
            and not mr.findSelfCollidingTriangles(mesh))


def print_halves(mesh):
    # Move the seam slightly if the center plane clips off a loose detail.
    for shift in (0, 0.4, -0.4, 0.9, -0.9, 1.5, -1.5):
        right, left = mr.ObjectMeshData(), mr.ObjectMeshData()
        right.mesh = mr.Mesh(mesh)
        cut = mr.DivideMeshWithPlaneParams()
        cut.otherPart = left
        x = mesh.computeBoundingBox().center().x + shift
        mr.divideMeshWithPlane(right, mr.Plane3f(mr.Vector3f(1, 0, 0), x), cut)
        if one_solid(left.mesh) and one_solid(right.mesh):
            break
    else:
        raise ValueError("No clean center cut.")

    for label, half, side in (("left", left.mesh, -1), ("right", right.mesh, 1)):
        rotation = mr.Matrix3f(mr.Vector3f(0, 0, -side), mr.Vector3f(0, 1, 0),
                               mr.Vector3f(side, 0, 0))
        half.transform(mr.AffineXf3f(rotation, mr.Vector3f(0, 0, -side * x)))
        yield label, half


def save_stl(path, mesh):
    if not path.exists():
        with path.open("xb") as out:
            mr.saveMesh(mesh, "*.stl", out)


def export_model(parts, folder, args):
    if folder.exists() and any(folder.glob("*.stl")):
        print(f"Skipping existing {folder.name}. Use a new --output to regenerate.")
        return
    vertices = assemble(parts).reshape(-1, 3)
    source_length = np.ptp(vertices[:, 1])
    length = source_length * 1000 / args.scale if args.scale else args.length
    vertices *= length / source_length
    faces = np.arange(len(vertices), dtype=np.int32).reshape(-1, 3)
    mesh = mesh_numpy.meshFromFacesVerts(faces, vertices.astype(np.float32))
    if not args.raw:
        mesh = solid_surface(mesh, args.thickness)

    box = mesh.computeBoundingBox()
    factor = length / box.size().y
    mesh.transform(mr.AffineXf3f(mr.Matrix3f.scale(factor), mr.Vector3f(0, 0, -box.min.z * factor)))
    folder.mkdir(parents=True, exist_ok=True)
    if args.raw:
        save_stl(folder / "raw.stl", mesh)
        return
    repair = mr.SelfIntersections.Settings()
    repair.method = repair.Method.CutAndFill
    repair.maxExpand = 1
    repair.relaxIterations = 1
    for _ in range(3):
        if not mr.findSelfCollidingTriangles(mesh):
            break
        mr.SelfIntersections.fix(mesh, repair)
        mesh = outer_shell(mesh)
    kit = {}
    for variant, body in (("plain", mesh), ("display", display_model(mesh))):
        if not one_solid(body):
            raise ValueError(f"{folder.name}: {variant} is not one closed solid.")
        kit[variant] = body
        for label, half in print_halves(body):
            kit[f"{variant}-{label}"] = half
    for name, part in kit.items():
        save_stl(folder / f"{name}.stl", part)
    size = mesh.computeBoundingBox().size()
    print(f"{folder.name}: {size.x:.2f} x {size.y:.2f} x {size.z:.2f} mm", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", nargs="?", type=Path, help="Game folder (default: find Steam)")
    parser.add_argument("--list", action="store_true", help="List models instead of exporting")
    parser.add_argument("--model", help="Export just one name or key")
    parser.add_argument("--raw", action="store_true", help="Keep the original open surfaces")
    parser.add_argument("--output", type=Path, default=Path("output"), help="STL folder")
    parser.add_argument("--thickness", type=float, default=1.0, help="Skin thickness in mm")
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--scale", type=lambda s: float(s.removeprefix("1:")), help="Scale, e.g. 1:72")
    size.add_argument("--length", type=float, default=150, help="Fore-aft length in mm (default 150)")
    args = parser.parse_args()
    for value in (args.length, args.scale, args.thickness):
        if value is not None and (not np.isfinite(value) or value <= 0):
            parser.error("Scale, length and thickness must be positive.")

    data = game_data(args.folder)
    models = list(roster(encyclopedia(data)))
    if args.list:
        for category, key, name, _ in models:
            print(f"{category:9} {key:30} {name}")
        return
    if args.model:
        query = args.model.casefold()
        exact = [m for m in models if query in (m[1].casefold(), m[2].casefold())]
        models = exact or [m for m in models if query in m[2].casefold()]
        if len(models) != 1:
            parser.error("Choose a unique name or key from --list.")

    output = args.output.resolve()
    if output.is_relative_to(data.parent):
        parser.error("Choose an output folder outside the game installation.")
    output.mkdir(parents=True, exist_ok=True)
    print(f"Output: {output}", flush=True)
    if not args.raw:
        save_stl(output / "stand.stl", stand())
    for category, _, name, unit in models:
        for variant, parts in variants(category, unit):
            folder = re.sub(r'[<>:"/\\|?*]', "_", name)
            if variant == "loaded":
                folder += " (default loadout)"
            export_model(parts, output / folder, args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        raise SystemExit(str(error))
