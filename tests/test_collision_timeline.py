import unittest

from pipeline.collision_timeline import collision_intervals, contact_triangles


class CollisionTimelineTests(unittest.TestCase):
    def test_contact_faces_are_deduplicated_and_converted_to_preview_coordinates(self):
        vertices = [(1, 2, 3), (4, 5, 6), (7, 8, 9)]
        faces = [(0, 1, 2)]
        self.assertEqual(contact_triangles(vertices, faces, [0, 0]),
                         [[[1, 3, -2], [4, 6, -5], [7, 9, -8]]])

    def test_groups_consecutive_samples_and_marks_the_peak_meshes(self):
        samples = [
            (1, {"Outer": 0, "Leg": 2}),
            (1.125, {"Outer": 0, "Shorts": 4}),
            (1.25, {}),
            (1.375, {"Outer": 0, "Shoe": 1}),
        ]
        results = collision_intervals(samples, 0.125, 24)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["start"], 1 / 24)
        self.assertEqual(results[0]["end"], 1.125 / 24)
        self.assertEqual(results[0]["time"], 1.125 / 24)
        self.assertEqual(results[0]["meshes"], ["Outer", "Shorts"])
        self.assertEqual(results[1]["frame"], 1.375)
