"""Headless analysis functions from Blender Skin Deformation Validator.

MIT License

Copyright (c) 2026 XinyiRan

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

import bpy

MAX_INFLUENCES = 4
TINY_RELATIVE_WEIGHT = 0.01
RAW_SUM_TOLERANCE = 0.01

AVERAGE_WEIGHT = 0.70
PEAK_WEIGHT = 0.30

PROBLEM_STRETCH_WEIGHT = 0.20
PROBLEM_COMPRESSION_WEIGHT = 0.30
PROBLEM_COLLAPSE_WEIGHT = 0.50
PROBLEM_INTERACTION_WEIGHT = 0.35


def get_armature(obj):

    if obj is None:
        return None

    for modifier in obj.modifiers:

        if (
            modifier.type == 'ARMATURE'
            and modifier.object is not None
        ):
            return modifier.object

    return None


def get_deform_group_indices(obj):

    armature = get_armature(obj)

    if armature is None:
        return set()

    deform_names = {
        bone.name
        for bone in armature.data.bones
        if bone.use_deform
    }

    return {
        group.index
        for group in obj.vertex_groups
        if group.name in deform_names
    }


def get_evaluated_positions(obj):

    depsgraph = bpy.context.evaluated_depsgraph_get()

    eval_obj = obj.evaluated_get(depsgraph)

    eval_mesh = eval_obj.to_mesh()

    try:

        return [
            vertex.co.copy()
            for vertex in eval_mesh.vertices
        ]

    finally:

        eval_obj.to_mesh_clear()


def scan_weights(obj):

    unweighted = []
    raw_sum = []
    too_many = []
    tiny = []

    deform_groups = get_deform_group_indices(obj)

    if not deform_groups:

        return {
            "error": "No deform bone groups found.",
            "unweighted": [],
            "raw_sum": [],
            "too_many": [],
            "tiny": [],
        }

    for vertex in obj.data.vertices:

        weights = []

        for element in vertex.groups:

            if element.group not in deform_groups:
                continue

            if element.weight <= 0.0:
                continue

            weights.append(
                (
                    element.group,
                    element.weight
                )
            )

        if not weights:

            unweighted.append(vertex.index)
            continue

        total = sum(
            weight
            for _, weight in weights
        )

        if abs(total - 1.0) > RAW_SUM_TOLERANCE:

            raw_sum.append(
                (
                    vertex.index,
                    total
                )
            )

        if total <= 0.0:
            continue

        relative = [
            (
                group,
                weight / total
            )
            for group, weight in weights
        ]

        meaningful = [
            weight
            for _, weight in relative
            if weight >= TINY_RELATIVE_WEIGHT
        ]

        if len(meaningful) > MAX_INFLUENCES:

            too_many.append(
                vertex.index
            )

        if any(
            0.0 < weight < TINY_RELATIVE_WEIGHT
            for _, weight in relative
        ):

            tiny.append(
                vertex.index
            )

    return {
        "error": None,
        "unweighted": unweighted,
        "raw_sum": raw_sum,
        "too_many": too_many,
        "tiny": tiny,
    }


def blended_local_score(values):

    if not values:
        return 0.0

    average = sum(values) / len(values)

    peak = max(values)

    return (
        average * AVERAGE_WEIGHT
        +
        peak * PEAK_WEIGHT
    )


def triangle_area(a, b, c):

    return (
        (b - a).cross(c - a).length
        * 0.5
    )


def calculate_problem_scores(
    stretch_scores,
    compression_scores,
    collapse_scores
):

    scores = []

    for stretch, compression, collapse in zip(
        stretch_scores,
        compression_scores,
        collapse_scores
    ):

        base = (
            stretch * PROBLEM_STRETCH_WEIGHT
            +
            compression * PROBLEM_COMPRESSION_WEIGHT
            +
            collapse * PROBLEM_COLLAPSE_WEIGHT
        )

        interaction = (
            min(
                compression,
                collapse
            )
            * PROBLEM_INTERACTION_WEIGHT
        )

        scores.append(
            base + interaction
        )

    return scores


def build_rest_cache(obj):

    armature = get_armature(obj)

    if armature is None:

        return (
            None,
            "No Armature Modifier found."
        )

    if obj.mode != 'OBJECT':

        try:

            bpy.ops.object.mode_set(
                mode='OBJECT'
            )

        except Exception:
            pass

    original_pose_position = (
        armature.data.pose_position
    )

    try:

        armature.data.pose_position = 'REST'

        bpy.context.view_layer.update()

        rest_positions = (
            get_evaluated_positions(obj)
        )

    finally:

        armature.data.pose_position = (
            original_pose_position
        )

        bpy.context.view_layer.update()

    mesh = obj.data

    if len(rest_positions) != len(mesh.vertices):

        return (
            None,
            (
                "Evaluated topology differs from "
                "the base mesh."
            )
        )

    # --------------------------------------------------------
    # Cache edges and rest lengths
    # --------------------------------------------------------

    edges = []

    for edge in mesh.edges:

        a, b = edge.vertices

        rest_length = (
            rest_positions[b]
            -
            rest_positions[a]
        ).length

        if rest_length <= 0.000001:
            continue

        edges.append(
            (
                a,
                b,
                rest_length
            )
        )

    # --------------------------------------------------------
    # Cache triangles and rest areas
    # --------------------------------------------------------

    mesh.calc_loop_triangles()

    triangles = []

    for tri in mesh.loop_triangles:

        a, b, c = tri.vertices

        rest_area = triangle_area(
            rest_positions[a],
            rest_positions[b],
            rest_positions[c]
        )

        if rest_area <= 0.0000001:
            continue

        triangles.append(
            (
                a,
                b,
                c,
                rest_area
            )
        )

    cache = {

        "object_name":
            obj.name,

        "vertex_count":
            len(mesh.vertices),

        "edges":
            edges,

        "triangles":
            triangles,

        "rest_positions":
            rest_positions,

        "last_frame":
            None,
    }

    return cache, None


def calculate_current_pose_scores(
    obj,
    cache
):

    current_positions = (
        get_evaluated_positions(obj)
    )

    vertex_count = (
        cache["vertex_count"]
    )

    if len(current_positions) != vertex_count:

        return {
            "error":
                (
                    "Evaluated topology changed. "
                    "Rebuild the Live Cache."
                )
        }

    stretch_local = [
        []
        for _ in range(vertex_count)
    ]

    compression_local = [
        []
        for _ in range(vertex_count)
    ]

    combined_local = [
        []
        for _ in range(vertex_count)
    ]

    collapse_local = [
        []
        for _ in range(vertex_count)
    ]

    # ========================================================
    # EDGE DEFORMATION
    # ========================================================

    for (
        a,
        b,
        rest_length
    ) in cache["edges"]:

        current_length = (
            current_positions[b]
            -
            current_positions[a]
        ).length

        ratio = (
            current_length
            /
            rest_length
        )

        stretch = 0.0
        compression = 0.0

        if ratio > 1.0:

            stretch = ratio - 1.0

        elif ratio < 1.0:

            compression = (
                1.0
                /
                max(
                    ratio,
                    0.000001
                )
            ) - 1.0

        combined = max(
            stretch,
            compression
        )

        stretch_local[a].append(
            stretch
        )

        stretch_local[b].append(
            stretch
        )

        compression_local[a].append(
            compression
        )

        compression_local[b].append(
            compression
        )

        combined_local[a].append(
            combined
        )

        combined_local[b].append(
            combined
        )

    # ========================================================
    # SURFACE COLLAPSE
    # ========================================================

    for (
        a,
        b,
        c,
        rest_area
    ) in cache["triangles"]:

        current_area = triangle_area(
            current_positions[a],
            current_positions[b],
            current_positions[c]
        )

        ratio = (
            current_area
            /
            rest_area
        )

        collapse = max(
            0.0,
            1.0 - ratio
        )

        collapse = min(
            collapse,
            1.0
        )

        collapse_local[a].append(
            collapse
        )

        collapse_local[b].append(
            collapse
        )

        collapse_local[c].append(
            collapse
        )

    # ========================================================
    # BLENDED VERTEX SCORES
    # ========================================================

    stretch_scores = [
        blended_local_score(values)
        for values in stretch_local
    ]

    compression_scores = [
        blended_local_score(values)
        for values in compression_local
    ]

    combined_scores = [
        blended_local_score(values)
        for values in combined_local
    ]

    collapse_scores = [
        blended_local_score(values)
        for values in collapse_local
    ]

    problem_scores = (
        calculate_problem_scores(
            stretch_scores,
            compression_scores,
            collapse_scores
        )
    )

    return {

        "error": None,

        "combined_scores":
            combined_scores,

        "stretch_scores":
            stretch_scores,

        "compression_scores":
            compression_scores,

        "collapse_scores":
            collapse_scores,

        "problem_scores":
            problem_scores,
    }


def analyze_distortion(
    obj,
    threshold
):

    cache, error = (
        build_rest_cache(obj)
    )

    if error:

        return {
            "error": error
        }

    results = (
        calculate_current_pose_scores(
            obj,
            cache
        )
    )

    if results["error"]:
        return results

    def get_high(scores):

        return [
            index
            for index, score
            in enumerate(scores)
            if score >= threshold
        ]

    def safe_max(values):

        return (
            max(values)
            if values
            else 0.0
        )

    def safe_average(values):

        return (
            sum(values) / len(values)
            if values
            else 0.0
        )

    for mode_name in [
        "combined",
        "stretch",
        "compression",
        "collapse",
        "problem",
    ]:

        scores = results[
            f"{mode_name}_scores"
        ]

        results[
            f"high_{mode_name}"
        ] = get_high(scores)

        results[
            f"max_{mode_name}"
        ] = safe_max(scores)

        results[
            f"avg_{mode_name}"
        ] = safe_average(scores)

    return results
