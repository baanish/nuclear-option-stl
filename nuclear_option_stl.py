"""Export Nuclear Option aircraft and weapons as binary STLs."""

import argparse
import os
import re
import tempfile
from pathlib import Path

import numpy as np
import UnityPy
from meshlib import mrmeshpy as mr, mrmeshnumpy as mesh_numpy
from scipy.interpolate import PchipInterpolator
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
                    if name in ("LandingGear", "WeaponManager", "RotorShaft",
                                "SwingWingController", "SwivelDuctSystem"):
                        components[name] = ref
            else:
                components[kind] = ref
        node = components["Transform"]
        t = node.read()
        yield node.path_id, t, components
        pending.extend(child.read().m_GameObject for child in t.m_Children if child.path_id)


def local_transform(t, rotation=None):
    p, q, s = t.m_LocalPosition, t.m_LocalRotation, t.m_LocalScale
    if rotation is None:
        rotation = Rotation.from_quat([q.x, q.y, q.z, q.w])
    matrix = np.eye(4)
    matrix[:3, :3] = rotation.as_matrix() * [s.x, s.y, s.z]
    matrix[:3, 3] = [p.x, p.y, p.z]
    return matrix


def euler(a):
    return Rotation.from_euler("zxy", [a.z, a.x, a.y], degrees=True)


def hover_pose(duct):
    pose = {}
    for door in duct.thrustDoors:
        pose[door.transform.path_id] = local_transform(door.transform.read(), euler(door.maxAngle))
    for panel in duct.movingPanels:
        matrix = local_transform(panel.transform.read(), euler(panel.maxRotation))
        p = panel.maxPosition
        matrix[:3, 3] = [p.x, p.y, p.z]
        pose[panel.transform.path_id] = matrix
    for bearing in duct.bearings:
        amount = bearing.adjustmentCurve.m_Curve[-1].value if bearing.useCurve else 1
        low, high = bearing.minAngles.z, bearing.maxAngles.z
        swivel = Rotation.from_euler("z", low + amount * (high - low), degrees=True)
        pose[bearing.transform.path_id] = local_transform(bearing.transform.read(), swivel)
    return pose


def flight_pose(nodes, position):
    """Collect references first: a gear leg can control doors on another branch."""
    hidden, gear, pose = set(), set(), {}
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
                pose[door.transform.path_id] = local_transform(door.transform.read(), euler(door.closedAngle))
        if position == "VTOL" and "SwivelDuctSystem" in components:
            pose.update(hover_pose(components["SwivelDuctSystem"].read()))
        if position == "unfolded" and "RotorShaft" in components:
            shaft = components["RotorShaft"].read()
            for blade in shaft.rotorHinges:
                pose[blade.hinge.path_id] = local_transform(blade.hinge.read(), Rotation.identity())
            if shaft.rotorHinges:
                hub = shaft.hubRotator
                phase = 30 if shaft.turnDirection else -30
                pose[hub.path_id] = local_transform(hub.read())
                pose[hub.path_id][:3, :3] @= Rotation.from_euler("y", phase, degrees=True).as_matrix()
        if position == "swept" and "SwingWingController" in components:
            controller = components["SwingWingController"].read()
            if not controller.displayAngleMax:
                continue
            for wing in controller.rotators:
                part = wing.part.read().m_GameObject.read().m_Component[0].component
                anchor = wing.anchor.read()
                pivot = local_transform(anchor.m_Father.read()) @ local_transform(anchor)
                sweep = np.eye(4)
                sweep[:3, :3] = Rotation.from_euler("z", wing.maxAngle, degrees=True).as_matrix()
                pose[part.path_id] = pivot @ sweep @ np.linalg.inv(pivot) @ local_transform(part.read())
                for pylon in wing.counterRotators:
                    pose[pylon.path_id] = local_transform(pylon.read()) @ sweep.T
    return hidden, gear, pose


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


def exterior_parts(nodes, stores, pylons, position="", parent=None):
    hidden, gear, pose = flight_pose(nodes, position)
    matrices = {0: np.eye(4) if parent is None else parent}
    for key, t, components in nodes:
        if key in gear or t.m_Father.path_id not in matrices:
            continue
        local = pose[key] if key in pose else local_transform(t)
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
    positions = {
        "UtilityHelo1": ("folded", "unfolded"),
        "FastBomber1": ("swept", "unswept"),
        "SmallFighter1": ("forward flight", "VTOL"),
    }
    for position in positions.get(unit.jsonKey, ("",)):
        suffix = f" ({position})" if position else ""
        yield suffix, exterior_parts(nodes, {}, pylons, position)
        if stores:
            yield suffix + " (default loadout)", exterior_parts(nodes, stores, pylons, position)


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


def curved_arm():
    """Join elliptical sections along the arm, from the foot to the peg seat."""
    profile = PchipInterpolator(
        [2, 10, 18, 28, 41, 50, 54],
        [(-24, 13, 7), (-29, 10, 6), (-31, 8, 5), (-26, 9, 4.5),
         (-5, 10, 4), (9, 7, 4), (11, 4, 3.8)],
    )
    vertices, faces = [], []
    count = 32
    for z in np.linspace(2, 54, 65):
        y, depth, width = profile(z)
        start = len(vertices)
        for i, angle in enumerate(np.linspace(0, 2 * np.pi, count, endpoint=False)):
            vertices.append((width * np.cos(angle), y + depth * np.sin(angle), z))
            if start:
                a, b = start + i, start + (i + 1) % count
                faces.extend([(a - count, b - count, b), (a - count, b, a)])
    for i in range(1, count - 1):
        faces.extend([(0, i + 1, i), (start, start + i, start + i + 1)])
    return mesh_numpy.meshFromFacesVerts(np.array(faces, np.int32), np.array(vertices, np.float32))


def stand():
    corners = mr.Mesh()
    for x, y in ((-25, 33), (25, 33), (-16, -36), (16, -36)):
        corners.addMesh(cylinder(7, 3, x, y, 0))
        corners.addMesh(cylinder(6, 2, x, y, 2))
    base = mr.makeConvexHull(corners)
    seat = combine(cylinder(4.5, 5, 0, 0, -5), cylinder(2, 9.5, 0, 0, -4))
    pitch = mr.Matrix3f.rotation(mr.Vector3f(1, 0, 0), np.radians(15))
    seat.transform(mr.AffineXf3f(pitch, mr.Vector3f(0, 10, 56)))
    return combine(combine(base, curved_arm()), seat)


def display_model(mesh):
    bounds = mesh.computeBoundingBox()
    x = bounds.center().x
    y = mesh.findCenterFromFaces().y
    ray = mr.Line3f(mr.Vector3f(x, y, -1), mr.Vector3f(0, 0, 1))
    hit = mr.rayMeshIntersect(mesh, ray)
    above = bounds.max.z + 1
    top = mr.rayMeshIntersect(mesh, mr.Line3f(mr.Vector3f(x, y, above), mr.Vector3f(0, 0, -1)))
    if not hit or not top:
        raise ValueError("No body at the stand position.")
    underside = hit.distanceAlongLine - 1
    overlap = min(2, (above - top.distanceAlongLine - underside) / 2)
    z = min(underside - 7, -1)
    boss = cylinder(4.25, underside - z + overlap, x, y, z)
    socket = cylinder(2.25, 7, x, y, z - 1)
    return combine(combine(mesh, boss), socket, mr.BooleanOperation.DifferenceAB)


def one_solid(mesh):
    return (mesh.topology.isClosed() and mesh.volume() > 0
            and mr.MeshComponents.getNumComponents(mesh) == 1
            and not mr.findSelfCollidingTriangles(mesh))


def box(low, high):
    return mr.makeBoxMesh(mr.Box3f(mr.Vector3f(*low), mr.Vector3f(*high)))


def spring_clip():
    """A slit lets both arms flex inward as their tapered ridges pass the socket lips."""
    clip = box((-4.8, -1.2, 0), (4.8, 1.2, 3.2))
    for z in (0.8, 2.4):
        ridge = box((2.1, -1.15, z - 0.78), (4.6, 1.15, z + 0.78))
        ridge.addMesh(box((2.2, -1.7, z - 0.1), (4.5, 1.7, z + 0.1)))
        clip = combine(clip, mr.makeConvexHull(ridge))
    slot = box((-3.5, -0.4, -1), (6, 0.4, 4))
    return combine(clip, slot, mr.BooleanOperation.DifferenceAB)


POCKET = ((1.85, 5.05, 1.4), (1.35, 4.9, 1.9))


def clip_sites(mesh, offset):
    """Find two separated pockets with solid material around the entire recess."""
    bounds = mesh.computeBoundingBox()
    span, center = bounds.size().y, bounds.center().y
    envelopes = [box(-np.array(size), size) for size in POCKET]
    positions = np.arange(center - span / 2 + 6, center + span / 2 - 5, 2)
    sites = []
    for target in (center - span / 5, center + span / 5):
        for y in sorted(positions, key=lambda y: abs(y - target)):
            if sites and abs(sites[0][0] - y) < 12:
                continue
            candidates = []
            for z in np.arange(bounds.min.z + 2.5, bounds.max.z - 2, 0.25):
                point = mr.Vector3f(offset, y, z)
                depth = -mesh.signedDistance(point)
                if depth >= 2.5:
                    candidates.append((depth, z, point))
            for _, z, point in sorted(candidates, reverse=True):
                location = mr.AffineXf3f.translation(point)
                if all(mr.findDistance(mesh, part, location, 1).distSq >= 0.6 ** 2 for part in envelopes):
                    sites.append((y, z))
                    break
            else:
                continue
            break
    return sites


def cut_sockets(half, sites, side):
    for y, z in sites:
        x = -side * z
        (depth, length, width), (lip_depth, lip_length, lip_width) = POCKET
        mouth = box((x - width, y - length, -1), (x + width, y + length, depth))
        recess = box((x - lip_width, y - lip_length, 0.45), (x + lip_width, y + lip_length, lip_depth))
        half = combine(half, combine(mouth, recess), mr.BooleanOperation.DifferenceAB)
    if not one_solid(half):
        raise ValueError("Invalid clip pocket.")
    return half


def reinforce_shell(body, plain):
    """Three open-backed gun pods need material inside the shell to hold the clips."""
    bounds = plain.computeBoundingBox()
    if bounds.size().y < 80:
        return body
    x = bounds.center().x
    for fraction in (0.38, 0.56):
        y = bounds.min.y + fraction * bounds.size().y
        ray = mr.Line3f(mr.Vector3f(x, y, -1), mr.Vector3f(0, 0, 1))
        hit = mr.rayMeshIntersect(plain, ray)
        if hit:
            z = hit.distanceAlongLine - 0.45
            body = combine(body, box((x - 2.8, y - 7, z), (x + 2.8, y + 7, z + 5.5)))
    return body


def print_halves(mesh, fore_aft, name):
    labels = ("left", "right")
    if fore_aft:
        labels = ("tail", "nose")
        mesh = mr.Mesh(mesh)
        turn = mr.Matrix3f(mr.Vector3f(0, 1, 0), mr.Vector3f(-1, 0, 0), mr.Vector3f(0, 0, 1))
        mesh.transform(mr.AffineXf3f.linear(turn))
    normal = mr.Vector3f(1, 0, 0)
    center = mesh.computeBoundingBox().center().x
    # Move the seam slightly if the center plane clips off a loose detail.
    for shift in (0, 0.4, -0.4, 0.9, -0.9, 1.5, -1.5):
        negative, positive = mr.ObjectMeshData(), mr.ObjectMeshData()
        positive.mesh = mr.Mesh(mesh)
        cut = mr.DivideMeshWithPlaneParams()
        cut.otherPart = negative
        offset = center + shift
        mr.divideMeshWithPlane(positive, mr.Plane3f(normal, offset), cut)
        if one_solid(negative.mesh) and one_solid(positive.mesh):
            break
    else:
        raise ValueError("No clean center cut.")

    sites = clip_sites(mesh, offset)
    if len(sites) != 2:
        print(f"{name}: no room for two clips. Use the whole STL or glue the halves.")
        sites = []
    for label, half, side in zip(labels, (negative.mesh, positive.mesh), (-1, 1)):
        down = mr.Vector3f(0, 0, -side)
        rotation = mr.Matrix3f(down, mr.Vector3f(0, 1, 0), normal * side)
        half.transform(mr.AffineXf3f(rotation, mr.Vector3f(0, 0, -side * offset)))
        yield label, cut_sockets(half, sites, side)


def save_stl(path, mesh):
    if path.exists():
        print(f"Keeping existing {path.name}. Use a new --output to regenerate.")
        return
    with path.open("xb") as out:
        mr.saveMesh(mesh, "*.stl", out)


def save_kit(folder, kit):
    staging = Path(tempfile.mkdtemp(dir=folder.parent, prefix=".incomplete-"))
    for name, part in kit.items():
        save_stl(staging / f"{name}.stl", part)
    staging.rename(folder)


def export_model(parts, folder, args, key):
    if folder.exists():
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

    bounds = mesh.computeBoundingBox()
    if not args.raw and bounds.size().y < length - 0.01:
        print(f"{folder.name}: detached detail lost at a tip. Check the preview before printing.")
    factor = length / bounds.size().y
    mesh.transform(mr.AffineXf3f(mr.Matrix3f.scale(factor), mr.Vector3f(0, 0, -bounds.min.z * factor)))
    if args.raw:
        save_kit(folder, {"raw": mesh})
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
        if key in ("gunpod_25mm_trainer", "gun_30mm_rotary_pod", "gun_57mm_pod"):
            body = reinforce_shell(body, mesh)
        for label, half in print_halves(body, key == "Fighter1", f"{folder.name} {variant}"):
            kit[f"{variant}-{label}"] = half
    save_kit(folder, kit)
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
    install = data.parent if data.name == "NuclearOption_Data" else data
    if output.is_relative_to(install):
        parser.error("Choose an output folder outside the game installation.")
    output.mkdir(parents=True, exist_ok=True)
    print(f"Output: {output}", flush=True)
    if not args.raw:
        save_stl(output / "stand.stl", stand())
        save_stl(output / "clip.stl", spring_clip())
        sample = box((-4, -7, 0), (4, 7, 3.2))
        save_stl(output / "fit-test.stl", cut_sockets(sample, [(0, 0)], 1))
    failures = []
    for category, key, name, unit in models:
        try:
            for suffix, parts in variants(category, unit):
                folder = re.sub(r'[<>:"/\\|?*]', "_", name) + suffix
                if args.raw:
                    folder += " (raw)"
                export_model(parts, output / folder, args, key)
        except (ValueError, RuntimeError) as error:
            failures.append(f"{name}: {error}")
    if failures:
        raise SystemExit("Failed exports:\n" + "\n".join(failures))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        raise SystemExit(str(error))
