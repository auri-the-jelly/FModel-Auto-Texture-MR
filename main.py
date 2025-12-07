import bpy
import json
import os
import re
import logging

logging.basicConfig(level=logging.INFO)


def remove_nodes(node_tree):
    for node in list(node_tree.nodes):
        node_tree.nodes.remove(node)


SUPPORTED_TEXTURE_EXTENSIONS = (
    ".png",
    ".tga",
    ".tif",
    ".tiff",
    ".bmp",
    ".jpg",
    ".jpeg",
    ".exr",
    ".hdr",
    ".dds",
)


def find_texture_path(texture_name, directories):
    """Locate the first texture whose filename starts with texture_name."""
    if not texture_name:
        return None

    normalized = texture_name.lower()

    for base_path in directories:
        if not os.path.isdir(base_path):
            continue

        for root, _, files in os.walk(base_path):
            for filename in files:
                name_lower = filename.lower()
                if not name_lower.startswith(normalized):
                    continue

                _, ext = os.path.splitext(filename)
                if ext.lower() not in SUPPORTED_TEXTURE_EXTENSIONS:
                    continue

                return os.path.join(root, filename)

    return None


def normalize_texture_key(name):
    return re.sub(r"[\s_]+", "", name).lower()


CANONICAL_MAP = {
    "diffuse": "Diffuse",
    "basecolor": "Diffuse",
    "opacitymask": "OpacityMask",
    "alpha": "OpacityMask",
    "orm": "ORM",
    "specular": "Specular",
    "emission": "Emission",
    "emissive": "Emission",
    "normal": "Normal",
}

CANONICAL_SETTINGS = {
    "Diffuse": {"colorspace": "sRGB"},
    "OpacityMask": {"colorspace": "Non-Color"},
    "ORM": {"colorspace": "sRGB"},
    "Specular": {"colorspace": "Non-Color"},
    "Emission": {"colorspace": "Non-Color"},
    "Normal": {"colorspace": "Non-Color"},
}

TARGET_CANONICALS = ["Diffuse", "OpacityMask", "ORM", "Specular", "Emission", "Normal"]


def setup_material(context, json_file_path, texture_directories):
    if not json_file_path or not os.path.isfile(json_file_path):
        print("Error: JSON file path is not valid or not provided.")
        return {"CANCELLED"}

    if not texture_directories:
        print("Error: Texture directories path is not provided.")
        return {"CANCELLED"}

    with open(json_file_path, "r") as json_file:
        try:
            mat_data = json.load(json_file)
        except json.JSONDecodeError as e:
            print(f"Error decoding JSON in file '{json_file_path}': {e}")
            mat_data = {}

    textures = {}
    if isinstance(mat_data, dict):
        raw_textures = mat_data.get("Textures", {})
        textures = {
            key: value.split("/")[-1].split(".")[0]
            for key, value in raw_textures.items()
            if isinstance(value, str)
        }
    elif isinstance(mat_data, list) and mat_data:
        textures_param_vals = mat_data[0].get("TextureParameterValues", [])
        pattern = re.compile(r"^/Game(.+)\..+$")
        for value in textures_param_vals:
            param_info = value.get("ParameterInfo", {})
            param_value = value.get("ParameterValue", {})
            param_name = param_info.get("Name")
            param_texture_path = param_value.get("ObjectPath")
            if not param_name or not param_texture_path:
                continue
            match = pattern.match(param_texture_path)
            if not match:
                continue
            path_parts = match.group(1).split("/")
            identifier = path_parts[-1]
            textures[param_name] = identifier.split(".")[0]

    material_name = os.path.splitext(os.path.basename(json_file_path))[0]

    print(f"Material Name: {material_name}")

    material = bpy.data.materials.get(material_name)

    if not material:
        print(f"Material '{material_name}' not found in Blender.")
        return

    material.use_nodes = True
    node_tree = material.node_tree
    remove_nodes(node_tree)

    nodes = node_tree.nodes
    links = node_tree.links

    principled_node = nodes.new(type="ShaderNodeBsdfPrincipled")
    principled_node.location = (0, 0)

    material_output_node = nodes.new(type="ShaderNodeOutputMaterial")
    material_output_node.location = (320, 0)
    links.new(principled_node.outputs["BSDF"], material_output_node.inputs["Surface"])

    multiply_node = nodes.new(type="ShaderNodeMixRGB")
    multiply_node.label = "Diffuse * AO"
    multiply_node.blend_type = "MULTIPLY"
    multiply_node.inputs["Fac"].default_value = 0.5
    multiply_node.inputs["Color1"].default_value = (1.0, 1.0, 1.0, 1.0)
    multiply_node.inputs["Color2"].default_value = (1.0, 1.0, 1.0, 1.0)
    multiply_node.location = (-280, 60)
    links.new(multiply_node.outputs["Color"], principled_node.inputs["Base Color"])

    # Prepare helpers for nodes reused across textures.
    separate_rgb_node = None
    normal_map_node = None

    texture_directories_list = [
        directory.strip()
        for directory in texture_directories.split(";")
        if directory.strip()
    ]

    canonical_identifiers = {}
    for texture_type, texture_name in textures.items():
        canonical = CANONICAL_MAP.get(normalize_texture_key(texture_type))
        if canonical and canonical not in canonical_identifiers:
            canonical_identifiers[canonical] = texture_name

    texture_y = 280

    print("Canonical textures:", canonical_identifiers)

    for canonical in TARGET_CANONICALS:
        identifier = canonical_identifiers.get(canonical)
        if not identifier:
            continue

        abs_texture_path = find_texture_path(identifier, texture_directories_list)

        if not abs_texture_path:
            print(
                f"No matching texture found for material '{material_name}' "
                f"and canonical '{canonical}'."
            )
            continue

        texture_node = nodes.new(type="ShaderNodeTexImage")
        texture_node.label = f"{material_name}_{canonical}"
        texture_node.name = f"{canonical}_Texture"
        texture_node.location = (-860, texture_y)
        texture_y -= 260

        try:
            image = bpy.data.images.load(abs_texture_path)
            texture_node.image = image
            colorspace = CANONICAL_SETTINGS.get(canonical, {}).get("colorspace")
            if colorspace:
                texture_node.image.colorspace_settings.name = colorspace
        except RuntimeError as e:
            print(f"Error loading image '{abs_texture_path}': {e}")
            nodes.remove(texture_node)
            continue

        color_output = texture_node.outputs.get("Color")
        alpha_output = texture_node.outputs.get("Alpha")

        if canonical == "Diffuse":
            if color_output:
                links.new(color_output, multiply_node.inputs["Color1"])
        elif canonical == "OpacityMask":
            target_output = alpha_output or color_output
            if target_output:
                links.new(target_output, principled_node.inputs["Alpha"])
        elif canonical == "ORM":
            if not separate_rgb_node:
                separate_rgb_node = nodes.new(type="ShaderNodeSeparateColor")
                separate_rgb_node.location = (-520, -60)
            if color_output:
                links.new(color_output, separate_rgb_node.inputs["Color"])
                links.new(separate_rgb_node.outputs[0], multiply_node.inputs["Color2"])
                links.new(separate_rgb_node.outputs[1], principled_node.inputs["Roughness"])
                links.new(separate_rgb_node.outputs[2], principled_node.inputs["Metallic"])
        elif canonical == "Specular":
            specular_input = (
                principled_node.inputs.get("Specular IOR Level")
                or principled_node.inputs.get("Specular")
            )
            if color_output and specular_input:
                links.new(color_output, specular_input)
        elif canonical == "Emission":
            if color_output:
                links.new(color_output, principled_node.inputs["Emission Strength"])
        elif canonical == "Normal":
            if not normal_map_node:
                normal_map_node = nodes.new(type="ShaderNodeNormalMap")
                normal_map_node.location = (-280, -320)
                normal_map_node.space = "TANGENT"
            if color_output:
                links.new(color_output, normal_map_node.inputs["Color"])
                links.new(normal_map_node.outputs["Normal"], principled_node.inputs["Normal"])

        print(f"Loaded texture: {abs_texture_path}")


class MATERIAL_OT_setup(bpy.types.Operator):
    bl_idname = "material.setup_ue_texture"
    bl_label = "Setup UE Texture"

    def execute(self, context):
        json_file_path = context.scene.json_file_path
        materials_directory = context.scene.materials_directory
        texture_directories = context.scene.texture_directories

        if not texture_directories:
            self.report({"ERROR"}, "Texture directories path is not provided.")
            return {"CANCELLED"}

        json_targets = []

        if materials_directory:
            if not os.path.isdir(materials_directory):
                self.report({"ERROR"}, "Materials directory path is not valid.")
                return {"CANCELLED"}

            json_targets = sorted(
                [
                    entry.path
                    for entry in os.scandir(materials_directory)
                    if entry.is_file() and entry.name.lower().endswith(".json")
                ]
            )

            if not json_targets:
                self.report(
                    {"ERROR"}, "No JSON material files found in the selected directory."
                )
                return {"CANCELLED"}
        elif json_file_path:
            if not os.path.isfile(json_file_path):
                self.report({"ERROR"}, "JSON file path is not valid or not provided.")
                return {"CANCELLED"}
            json_targets = [json_file_path]
        else:
            self.report(
                {"ERROR"}, "Please select a JSON file or a folder containing materials."
            )
            return {"CANCELLED"}

        for json_path in json_targets:
            setup_material(context, json_path, texture_directories)

        self.report({"INFO"}, f"Processed {len(json_targets)} material file(s).")
        return {"FINISHED"}


class Combine_PT_Panel(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "PSK / PSA"
    bl_label = "Import textures from JSON"

    def draw(self, context):
        layout = self.layout
        layout.label(text="How to Use")
        layout.prop(context.scene, "materials_directory")
        layout.prop(context.scene, "json_file_path")
        layout.prop(context.scene, "texture_directories")
        layout.operator(MATERIAL_OT_setup.bl_idname, icon="MESH_DATA")


def register():
    bpy.utils.register_class(MATERIAL_OT_setup)
    bpy.utils.register_class(Combine_PT_Panel)
    bpy.types.Scene.json_file_path = bpy.props.StringProperty(
        name="JSON File Path", subtype="FILE_PATH"
    )
    bpy.types.Scene.materials_directory = bpy.props.StringProperty(
        name="Materials Folder", subtype="DIR_PATH",
        description="Directory containing multiple JSON material files"
    )
    bpy.types.Scene.texture_directories = bpy.props.StringProperty(
        name="Texture Directories", subtype="DIR_PATH"
    )


def unregister():
    bpy.utils.unregister_class(MATERIAL_OT_setup)
    bpy.utils.unregister_class(Combine_PT_Panel)
    del bpy.types.Scene.json_file_path
    del bpy.types.Scene.materials_directory
    del bpy.types.Scene.texture_directories


if __name__ == "__main__":
    register()
