"""
XR Model Optimizer — Blender Pipeline Script
=============================================
Called headless by xr_optimizer_gui.py. Reads a JSON config file
and processes each model through the optimization pipeline.

Usage (called automatically by GUI):
  blender --background --python xr_optimizer_blender.py -- --config job_config.json

Pipeline steps (configurable):
  1. Clean topology (merge duplicate verts, remove loose geometry)
  2. Remove small detached parts (floating debris)
  3. Merge objects by material (reduce draw calls)
  4. Decimation (collapse to target tri count)
  5. Auto-smooth normals
  6. Texture downscale (resize embedded textures)
  7. Export (same format, overwrite with backup)

Config JSON format:
{
    "global_settings": {
        "target_tris": 20000,
        "min_tris_skip": 5000,
        "backup": true,
        "pipeline": {
            "clean_topology": true,
            "remove_small_parts": true,
            "remove_small_parts_threshold": 0.01,
            "merge_by_material": true,
            "decimate": true,
            "auto_smooth": true,
            "auto_smooth_angle": 30,
            "texture_downscale": true,
            "texture_max_size": 2048
        }
    },
    "models": [
        {
            "path": "C:/project/models/chair.fbx",
            "target_tris": 15000   // optional override
        }
    ]
}
"""

import bpy
import bmesh
import os
import sys
import json
import shutil
import csv
import time
import math
from pathlib import Path


# ============================================================
# ARGUMENT PARSING
# ============================================================
def get_config():
    argv = sys.argv
    if "--" not in argv:
        print("ERROR: No arguments provided. Use: -- --config path.json")
        sys.exit(1)

    args = argv[argv.index("--") + 1:]
    config_path = None
    i = 0
    while i < len(args):
        if args[i] == "--config" and i + 1 < len(args):
            config_path = args[i + 1]
            i += 2
        else:
            i += 1

    if not config_path or not os.path.exists(config_path):
        print(f"ERROR: Config file not found: {config_path}")
        sys.exit(1)

    with open(config_path, 'r') as f:
        return json.load(f)


# ============================================================
# PROGRESS REPORTING
# ============================================================
# The GUI reads stdout lines starting with "PROGRESS:" to update its bar
def report_progress(current, total, model_name, step=""):
    pct = int((current / max(total, 1)) * 100)
    msg = f"PROGRESS:{pct}|{current}/{total}|{model_name}|{step}"
    print(msg, flush=True)


def report_result(model_path, status, original_tris, final_tris, time_sec, details=""):
    msg = f"RESULT:{model_path}|{status}|{original_tris}|{final_tris}|{time_sec:.1f}|{details}"
    print(msg, flush=True)


# ============================================================
# SCENE UTILITIES
# ============================================================
def clear_scene():
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    for block_type in [bpy.data.meshes, bpy.data.materials,
                       bpy.data.textures, bpy.data.images]:
        for block in list(block_type):
            if block.users == 0:
                block_type.remove(block)


def get_mesh_objects():
    return [obj for obj in bpy.data.objects if obj.type == 'MESH']


def get_total_tris(objects=None):
    if objects is None:
        objects = get_mesh_objects()
    total = 0
    for obj in objects:
        if obj.type == 'MESH':
            depsgraph = bpy.context.evaluated_depsgraph_get()
            eval_obj = obj.evaluated_get(depsgraph)
            mesh = eval_obj.to_mesh()
            mesh.calc_loop_triangles()
            total += len(mesh.loop_triangles)
            eval_obj.to_mesh_clear()
    return total


def get_object_tris(obj):
    if obj.type != 'MESH':
        return 0
    depsgraph = bpy.context.evaluated_depsgraph_get()
    eval_obj = obj.evaluated_get(depsgraph)
    mesh = eval_obj.to_mesh()
    mesh.calc_loop_triangles()
    count = len(mesh.loop_triangles)
    eval_obj.to_mesh_clear()
    return count


def ensure_active_and_selected(obj):
    bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    obj.hide_set(False)
    obj.hide_viewport = False


def record_transforms():
    data = {}
    for obj in get_mesh_objects():
        data[obj.name] = {
            "location": obj.location.copy(),
            "rotation": obj.rotation_euler.copy(),
            "scale": obj.scale.copy(),
        }
    return data


def restore_transforms(data):
    for obj in get_mesh_objects():
        if obj.name in data:
            d = data[obj.name]
            obj.location = d["location"]
            obj.rotation_euler = d["rotation"]
            obj.scale = d["scale"]


# ============================================================
# IMPORT / EXPORT
# ============================================================
def import_model(filepath):
    ext = Path(filepath).suffix.lower()
    try:
        if ext == ".fbx":
            bpy.ops.import_scene.fbx(filepath=filepath)
        elif ext == ".obj":
            if bpy.app.version >= (3, 6, 0):
                bpy.ops.wm.obj_import(filepath=filepath)
            else:
                bpy.ops.import_scene.obj(filepath=filepath)
        elif ext in (".glb", ".gltf"):
            bpy.ops.import_scene.gltf(filepath=filepath)
        else:
            return False
    except Exception as e:
        print(f"  [ERROR] Import failed: {e}")
        return False
    return True


def export_model(filepath, original_ext, bake_anim=False):
    ext = original_ext.lower()
    bpy.ops.object.select_all(action='SELECT')
    try:
        if ext == ".fbx":
            bpy.ops.export_scene.fbx(
                filepath=filepath,
                use_selection=True,
                apply_scale_options='FBX_SCALE_ALL',
                bake_space_transform=False,
                mesh_smooth_type='FACE',
                path_mode='COPY',
                embed_textures=True,
                bake_anim=bake_anim,
            )
        elif ext == ".obj":
            if bpy.app.version >= (3, 6, 0):
                bpy.ops.wm.obj_export(filepath=filepath)
            else:
                bpy.ops.export_scene.obj(filepath=filepath, use_selection=True)
        elif ext in (".glb", ".gltf"):
            export_format = 'GLB' if ext == ".glb" else 'GLTF_SEPARATE'
            bpy.ops.export_scene.gltf(
                filepath=filepath,
                use_selection=True,
                export_format=export_format,
            )
        else:
            return False
    except Exception as e:
        print(f"  [ERROR] Export failed: {e}")
        return False
    return True


# ============================================================
# PIPELINE STEPS
# ============================================================

def step_clean_topology(objects):
    """Merge duplicate vertices, remove degenerate geometry, fix normals."""
    print("  [STEP] Clean topology")
    for obj in objects:
        if obj.type != 'MESH':
            continue
        ensure_active_and_selected(obj)

        bm = bmesh.new()
        bm.from_mesh(obj.data)

        # Remove duplicate vertices (within small threshold)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.0001)

        # Remove degenerate faces (zero-area)
        degenerate = [f for f in bm.faces if f.calc_area() < 0.000001]
        if degenerate:
            bmesh.ops.delete(bm, geom=degenerate, context='FACES')

        # Remove loose vertices (not connected to any face)
        loose_verts = [v for v in bm.verts if not v.link_faces]
        if loose_verts:
            bmesh.ops.delete(bm, geom=loose_verts, context='VERTS')

        # Remove loose edges
        loose_edges = [e for e in bm.edges if not e.link_faces]
        if loose_edges:
            bmesh.ops.delete(bm, geom=loose_edges, context='EDGES')

        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()

        # Recalculate normals
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(obj.data)
        bm.free()

    print(f"    Cleaned {len(objects)} objects")


def step_remove_small_parts(objects, threshold=0.01):
    """Remove small detached mesh islands below a volume/area threshold.
    Threshold is relative to the largest part (0.01 = 1% of largest)."""
    print(f"  [STEP] Remove small parts (threshold: {threshold*100:.1f}%)")
    total_removed = 0

    for obj in objects:
        if obj.type != 'MESH':
            continue
        ensure_active_and_selected(obj)

        bm = bmesh.new()
        bm.from_mesh(obj.data)

        if len(bm.faces) < 10:
            bm.free()
            continue

        # Find connected components (islands)
        islands = []
        visited = set()

        for face in bm.faces:
            if face.index in visited:
                continue
            # BFS to find connected island
            island = []
            queue = [face]
            while queue:
                f = queue.pop()
                if f.index in visited:
                    continue
                visited.add(f.index)
                island.append(f)
                for edge in f.edges:
                    for linked_face in edge.link_faces:
                        if linked_face.index not in visited:
                            queue.append(linked_face)
            islands.append(island)

        if len(islands) <= 1:
            bm.free()
            continue

        # Find largest island by face count
        largest_count = max(len(island) for island in islands)

        # Remove islands below threshold
        faces_to_remove = []
        for island in islands:
            ratio = len(island) / largest_count
            if ratio < threshold:
                faces_to_remove.extend(island)
                total_removed += len(island)

        if faces_to_remove:
            bmesh.ops.delete(bm, geom=faces_to_remove, context='FACES')

        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()

    print(f"    Removed {total_removed} faces from small parts")


def step_merge_by_material(objects):
    """Merge objects that share the same material to reduce draw calls.
    Only merges objects with a single material each."""
    print("  [STEP] Merge objects by material")

    # Group objects by their material
    material_groups = {}
    ungrouped = []

    for obj in objects:
        if obj.type != 'MESH':
            continue
        if len(obj.data.materials) == 1 and obj.data.materials[0] is not None:
            mat_name = obj.data.materials[0].name
            if mat_name not in material_groups:
                material_groups[mat_name] = []
            material_groups[mat_name].append(obj)
        elif len(obj.data.materials) == 0:
            # No material — group these together
            if "__no_material__" not in material_groups:
                material_groups["__no_material__"] = []
            material_groups["__no_material__"].append(obj)
        else:
            ungrouped.append(obj)

    merged_count = 0
    for mat_name, group in material_groups.items():
        if len(group) < 2:
            continue

        # Select all objects in group
        bpy.ops.object.select_all(action='DESELECT')
        for obj in group:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = group[0]

        try:
            bpy.ops.object.join()
            merged_count += len(group) - 1
        except Exception as e:
            print(f"    [WARN] Could not merge group '{mat_name}': {e}")

    print(f"    Merged {merged_count} objects ({len(material_groups)} material groups)")


def step_decimate(objects, target_tris=None, ratio=None, per_object_max=None):
    """Decimate meshes with multiple strategies.
    
    Modes (checked in order of priority):
    - ratio: Fixed percentage reduction per object (0.0-1.0). 
             e.g., 0.5 = reduce each submesh by 50%
    - per_object_max: Max tris per individual submesh.
             e.g., 3000 = no submesh exceeds 3k tris
    - target_tris: Total tri budget distributed proportionally.
             Bigger submeshes get more reduction, tiny ones less.
    """
    current_total = get_total_tris(objects)
    mesh_objects = [obj for obj in objects if obj.type == 'MESH' and len(obj.data.polygons) >= 50]
    
    if not mesh_objects:
        return

    # Determine mode
    if ratio is not None:
        # Mode 1: Fixed ratio per object
        print(f"  [STEP] Decimate (ratio: {ratio:.0%} per object)")
        for obj in mesh_objects:
            _decimate_object(obj, ratio)
    
    elif per_object_max is not None:
        # Mode 2: Per-object max tris
        print(f"  [STEP] Decimate (per-object max: {per_object_max:,})")
        for obj in mesh_objects:
            obj_tris = get_object_tris(obj)
            if obj_tris <= per_object_max:
                continue
            obj_ratio = per_object_max / obj_tris
            obj_ratio = max(0.05, min(1.0, obj_ratio))
            _decimate_object(obj, obj_ratio)
    
    elif target_tris is not None:
        # Mode 3: Global target distributed proportionally
        print(f"  [STEP] Decimate (target: {target_tris:,}, current: {current_total:,})")
        if current_total <= target_tris:
            print(f"    Already below target, skipping")
            return
        
        # Distribute proportionally: each object keeps same share of the budget
        # but objects below a minimum threshold are left untouched
        MIN_TRIS_TO_DECIMATE = 50
        
        # Calculate per-object ratios proportionally
        obj_tris_list = []
        reducible_total = 0
        for obj in mesh_objects:
            t = get_object_tris(obj)
            obj_tris_list.append((obj, t))
            if t > MIN_TRIS_TO_DECIMATE:
                reducible_total += t
        
        if reducible_total <= 0:
            return
        
        # How much we need to remove from the reducible pool
        needed_reduction = current_total - target_tris
        reduction_ratio = needed_reduction / reducible_total
        reduction_ratio = max(0.0, min(0.95, reduction_ratio))
        
        for obj, obj_tris in obj_tris_list:
            if obj_tris <= MIN_TRIS_TO_DECIMATE:
                continue
            obj_ratio = 1.0 - reduction_ratio  # keep ratio
            obj_ratio = max(0.05, obj_ratio)
            _decimate_object(obj, obj_ratio)
    
    else:
        print("  [STEP] Decimate: no target/ratio/per_object_max specified, skipping")
        return

    final_total = get_total_tris()
    print(f"    Result: {final_total:,} tris ({(1 - final_total/max(current_total,1))*100:.1f}% reduction)")


def _decimate_object(obj, ratio):
    """Apply decimation to a single object."""
    ensure_active_and_selected(obj)
    
    before = len(obj.data.polygons)
    
    mod = obj.modifiers.new(name="XR_Decimate", type='DECIMATE')
    mod.decimate_type = 'COLLAPSE'
    mod.ratio = ratio
    mod.use_collapse_triangulate = True

    try:
        bpy.ops.object.modifier_apply(modifier=mod.name)
    except Exception as e:
        print(f"    [WARN] Decimate failed on {obj.name}: {e}")
        if mod.name in [m.name for m in obj.modifiers]:
            obj.modifiers.remove(mod)


def step_merge_all():
    """Merge ALL mesh objects into a single object."""
    print("  [STEP] Merge all into one")
    
    mesh_objects = get_mesh_objects()
    if len(mesh_objects) <= 1:
        print("    Already single object, skipping")
        return
    
    count = len(mesh_objects)
    
    bpy.ops.object.select_all(action='DESELECT')
    for obj in mesh_objects:
        obj.select_set(True)
        obj.hide_set(False)
        obj.hide_viewport = False
    
    bpy.context.view_layer.objects.active = mesh_objects[0]
    
    try:
        bpy.ops.object.join()
        print(f"    Merged {count} objects into one")
    except Exception as e:
        print(f"    [WARN] Merge failed: {e}")


def step_auto_smooth(objects, angle_degrees=30):
    """Apply auto-smooth normals."""
    print(f"  [STEP] Auto-smooth (angle: {angle_degrees}°)")
    angle_rad = math.radians(angle_degrees)

    for obj in objects:
        if obj.type != 'MESH':
            continue

        # Blender 4.x uses modifier-based auto smooth
        if bpy.app.version >= (4, 0, 0):
            # Clear existing sharp edges, set auto smooth via modifier
            ensure_active_and_selected(obj)

            # Check if auto smooth modifier already exists
            existing = [m for m in obj.modifiers if m.type == 'SMOOTH' or
                       (hasattr(m, 'mode') and getattr(m, 'mode', '') == 'AUTOSMOOTH')]

            if not existing:
                try:
                    # In Blender 4.x, auto smooth is done via shade smooth + sharp edges
                    bpy.ops.object.shade_smooth()
                    obj.data.use_auto_smooth = False  # Deprecated in 4.x but safe to call

                    # Use split normals based on angle
                    bm = bmesh.new()
                    bm.from_mesh(obj.data)
                    for edge in bm.edges:
                        if edge.calc_face_angle(0) > angle_rad:
                            edge.smooth = False
                        else:
                            edge.smooth = True
                    bm.to_mesh(obj.data)
                    bm.free()
                except Exception:
                    pass
        else:
            # Blender 3.x
            obj.data.use_auto_smooth = True
            obj.data.auto_smooth_angle = angle_rad
            ensure_active_and_selected(obj)
            try:
                bpy.ops.object.shade_smooth()
            except Exception:
                pass

    print(f"    Applied to {len([o for o in objects if o.type == 'MESH'])} objects")


def step_texture_downscale(max_size=2048):
    """Downscale all textures/images used in the scene above max_size."""
    print(f"  [STEP] Texture downscale (max: {max_size}px)")
    downscaled = 0

    for img in bpy.data.images:
        if img.size[0] == 0 or img.size[1] == 0:
            continue
        if img.size[0] <= max_size and img.size[1] <= max_size:
            continue

        # Calculate new size preserving aspect ratio
        w, h = img.size[0], img.size[1]
        if w >= h:
            new_w = max_size
            new_h = int(h * (max_size / w))
        else:
            new_h = max_size
            new_w = int(w * (max_size / h))

        # Ensure even dimensions
        new_w = max(2, new_w - (new_w % 2))
        new_h = max(2, new_h - (new_h % 2))

        print(f"    {img.name}: {w}x{h} → {new_w}x{new_h}")
        img.scale(new_w, new_h)
        downscaled += 1

    # Pack modified images so they're included in export
    try:
        bpy.ops.file.pack_all()
    except Exception:
        pass

    print(f"    Downscaled {downscaled} textures")


# ============================================================
# MAIN PROCESSING
# ============================================================
def process_model(model_entry, global_settings, model_index, total_models):
    filepath = model_entry["path"]
    filename = os.path.basename(filepath)
    ext = Path(filepath).suffix
    
    # Per-model pipeline overrides: merge global settings with model-specific ones
    pipeline = dict(global_settings["pipeline"])
    if "pipeline" in model_entry:
        pipeline.update(model_entry["pipeline"])

    # Per-model decimation overrides
    target_tris = model_entry.get("target_tris", global_settings.get("target_tris"))
    ratio = model_entry.get("ratio", global_settings.get("ratio"))
    per_object_max = model_entry.get("per_object_max", global_settings.get("per_object_max"))

    print(f"\n{'='*60}")
    print(f"[{model_index+1}/{total_models}] {filename}")
    print(f"{'='*60}")

    report_progress(model_index, total_models, filename, "importing")

    # Clear and import
    clear_scene()
    if not import_model(filepath):
        report_result(filepath, "IMPORT_FAILED", 0, 0, 0)
        return

    objects = get_mesh_objects()
    if not objects:
        print("  [SKIP] No mesh objects")
        report_result(filepath, "NO_MESHES", 0, 0, 0)
        return

    original_tris = get_total_tris(objects)
    print(f"  Original: {original_tris:,} tris, {len(objects)} objects")

    # Skip if below minimum
    min_tris = global_settings.get("min_tris_skip", 5000)
    if original_tris < min_tris:
        print(f"  [SKIP] Below minimum ({min_tris:,})")
        report_result(filepath, "SKIPPED_LOW", original_tris, original_tris, 0)
        return

    # Record transforms for pivot preservation
    transforms = record_transforms()
    start_time = time.time()

    # ---- PIPELINE EXECUTION ----

    step_num = 0
    total_steps = sum([
        pipeline.get("clean_topology", False),
        pipeline.get("remove_small_parts", False),
        pipeline.get("merge_all", False),
        pipeline.get("merge_by_material", False),
        pipeline.get("decimate", True),
        pipeline.get("auto_smooth", False),
        pipeline.get("texture_downscale", False),
    ])

    # Step 1: Clean topology
    if pipeline.get("clean_topology", True):
        step_num += 1
        report_progress(model_index, total_models, filename, f"clean topology ({step_num}/{total_steps})")
        step_clean_topology(get_mesh_objects())

    # Step 2: Remove small parts
    if pipeline.get("remove_small_parts", True):
        step_num += 1
        report_progress(model_index, total_models, filename, f"remove small parts ({step_num}/{total_steps})")
        threshold = pipeline.get("remove_small_parts_threshold", 0.01)
        step_remove_small_parts(get_mesh_objects(), threshold)

    # Step 3: Merge all (takes priority over merge_by_material)
    if pipeline.get("merge_all", False):
        step_num += 1
        report_progress(model_index, total_models, filename, f"merge all ({step_num}/{total_steps})")
        step_merge_all()
    elif pipeline.get("merge_by_material", True):
        step_num += 1
        report_progress(model_index, total_models, filename, f"merge by material ({step_num}/{total_steps})")
        step_merge_by_material(get_mesh_objects())

    # Step 4: Decimate (supports multiple modes)
    if pipeline.get("decimate", True):
        step_num += 1
        report_progress(model_index, total_models, filename, f"decimate ({step_num}/{total_steps})")
        step_decimate(
            get_mesh_objects(),
            target_tris=target_tris,
            ratio=ratio,
            per_object_max=per_object_max,
        )

    # Step 5: Auto-smooth
    if pipeline.get("auto_smooth", True):
        step_num += 1
        report_progress(model_index, total_models, filename, f"auto smooth ({step_num}/{total_steps})")
        angle = pipeline.get("auto_smooth_angle", 30)
        step_auto_smooth(get_mesh_objects(), angle)

    # Step 6: Texture downscale
    if pipeline.get("texture_downscale", True):
        step_num += 1
        report_progress(model_index, total_models, filename, f"texture downscale ({step_num}/{total_steps})")
        max_tex = pipeline.get("texture_max_size", 2048)
        step_texture_downscale(max_tex)

    # Restore transforms
    restore_transforms(transforms)

    elapsed = time.time() - start_time
    final_tris = get_total_tris()

    # Backup
    if global_settings.get("backup", True):
        backup_path = filepath + ".bak"
        if not os.path.exists(backup_path):
            shutil.copy2(filepath, backup_path)
            print(f"  Backup: {backup_path}")

    # Export
    bake_anim = pipeline.get("bake_anim", False)
    report_progress(model_index, total_models, filename, "exporting")
    if export_model(filepath, ext, bake_anim=bake_anim):
        reduction = (1 - final_tris / max(original_tris, 1)) * 100
        print(f"  Done: {original_tris:,} → {final_tris:,} tris ({reduction:.1f}% reduction) in {elapsed:.1f}s")
        report_result(filepath, "OK", original_tris, final_tris, elapsed)
    else:
        report_result(filepath, "EXPORT_FAILED", original_tris, final_tris, elapsed)


def main():
    config = get_config()
    global_settings = config["global_settings"]
    models = config["models"]

    print(f"\nXR Model Optimizer — Blender Pipeline")
    print(f"Models to process: {len(models)}")
    if "target_tris" in global_settings:
        print(f"Mode: target_tris = {global_settings['target_tris']:,}")
    elif "ratio" in global_settings:
        print(f"Mode: ratio = {global_settings['ratio']:.0%}")
    elif "per_object_max" in global_settings:
        print(f"Mode: per_object_max = {global_settings['per_object_max']:,}")
    print(f"Pipeline: {json.dumps(global_settings['pipeline'], indent=2)}")

    for i, model in enumerate(models):
        process_model(model, global_settings, i, len(models))

    report_progress(len(models), len(models), "Done", "complete")
    print(f"\n{'='*60}")
    print(f"ALL DONE — Processed {len(models)} models")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
