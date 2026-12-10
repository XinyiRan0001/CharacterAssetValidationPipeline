"""Summarize consecutive colliding samples for the preview timeline."""


def collision_intervals(samples, step, fps):
    intervals = []
    previous = None
    peak_count = 0
    for frame, contacts in samples:
        if not contacts:
            previous = None
            continue
        if previous is None or abs(frame - previous - step) > 1e-6:
            intervals.append({"start": frame / fps, "end": frame / fps})
            peak_count = 0
        interval = intervals[-1]
        interval["end"] = frame / fps
        count = sum(contacts.values())
        if count > peak_count:
            peak_count = count
            interval.update(time=frame / fps, frame=frame, meshes=list(contacts), count=count)
        previous = frame
    return intervals


def contact_triangles(vertices, faces, indices):
    """Return unique posed contact faces in glTF Y-up world coordinates."""
    return [
        [[float(vertices[v][0]), float(vertices[v][2]), -float(vertices[v][1])]
         for v in faces[index]]
        for index in sorted(set(indices))
    ]
