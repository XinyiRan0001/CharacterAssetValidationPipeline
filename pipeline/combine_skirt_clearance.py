"""Combine independent clearance bakes generated from the same character GLB."""
import json
import struct
from pipeline.repair_glb_skirt import read_glb,read_accessor


def selector(document, mesh_name):
    node_id, node=next((i,n) for i,n in enumerate(document["nodes"]) if n.get("name")==mesh_name and "skin" in n)
    return node_id,document["meshes"][node["mesh"]]


def combine_clearance(base, destination, paths, mesh_name="dress"):
    doc, source, offset=read_glb(base)
    node_id, mesh=selector(doc, mesh_name)
    primitive=mesh["primitives"][0]
    if primitive.get("targets"):
        raise ValueError("Start the batch with a skirt that has no shape edits.")
    binary=bytearray(source[offset:offset+doc["buffers"][0]["byteLength"]])
    targets=[]
    names=[]
    edits={}
    for candidate in paths:
        d, raw, off=read_glb(candidate)
        if raw[off:off+len(binary)] != binary:
            raise ValueError("All bakes must use the same source geometry and animation.")
        index, skirt=selector(d, mesh_name)
        start=len(targets)
        targets.extend(read_accessor(d,raw,off,target["POSITION"],kind="VEC3")
                       for target in skirt["primitives"][0]["targets"])
        names.extend(skirt["extras"]["targetNames"])
        for action in d["animations"]:
            for channel in action["channels"]:
                if channel["target"]!={"node":index,"path":"weights"}: continue
                if action["name"] in edits:
                    raise ValueError(f"Duplicate clip bake: {action['name']}")
                sampler=action["samplers"][channel["sampler"]]
                times=[row[0] for row in read_accessor(d,raw,off,sampler["input"],kind="SCALAR",weight=True)]
                values=[row[0] for row in read_accessor(d,raw,off,sampler["output"],kind="SCALAR",weight=True)]
                edits[action["name"]]=(start,len(targets),times,values)
    if len(targets)>=255:
        raise ValueError(f"Too many targets for the preview: {len(targets)}")

    def append(values,kind,width,bounds=False):
        binary.extend(bytes(-len(binary)%4))
        position=len(binary)
        for row in values:
            binary.extend(struct.pack("<"+"f"*width,*row))
        view=len(doc["bufferViews"])
        doc["bufferViews"].append({"buffer":0,"byteOffset":position,"byteLength":len(binary)-position})
        accessor={"bufferView":view,"componentType":5126,"count":len(values),"type":kind}
        if bounds:
            accessor.update(min=[min(row[i] for row in values) for i in range(width)],
                            max=[max(row[i] for row in values) for i in range(width)])
        doc["accessors"].append(accessor)
        return len(doc["accessors"])-1
    primitive["targets"]=[{"POSITION":append(values,"VEC3",3,True)} for values in targets]
    mesh["weights"]=[0]*len(targets)
    mesh.setdefault("extras",{})["targetNames"]=names
    for clip in doc["animations"]:
        if clip["name"] not in edits: continue
        start,end,times,values=edits[clip["name"]]
        width=end-start
        weights=[]
        for tick in range(len(times)):
            weights.extend([0]*start+values[tick*width:(tick+1)*width]+[0]*(len(targets)-end))
        channel=len(clip["samplers"])
        clip["samplers"].append({"input":append([(t,) for t in times],"SCALAR",1,True),
                                 "output":append([(w,) for w in weights],"SCALAR",1),
                                 "interpolation":"LINEAR"})
        clip["channels"].append({"sampler":channel,"target":{"node":node_id,"path":"weights"}})
    doc["buffers"][0]["byteLength"]=len(binary)
    binary.extend(bytes(-len(binary)%4))
    header=json.dumps(doc,ensure_ascii=False,separators=(",",":")).encode()
    header+=b" "*(-len(header)%4)
    with destination.open("xb") as out:
        out.write(struct.pack("<4sII",b"glTF",2,28+len(header)+len(binary)))
        out.write(struct.pack("<I4s",len(header),b"JSON")+header)
        out.write(struct.pack("<I4s",len(binary),b"BIN\0")+binary)
