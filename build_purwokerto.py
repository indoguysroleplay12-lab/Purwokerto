#!/usr/bin/env python3
"""Generator asset 3D Purwokerto dari OpenStreetMap -> GLB per chunk. Hanya pustaka standar.
Data (c) kontributor OpenStreetMap, lisensi ODbL."""
import argparse, json, math, os, struct, sys, time, urllib.parse, urllib.request

BBOX = (-7.470, 109.190, -7.380, 109.280)   # selatan, barat, utara, timur
ORIGIN = (-7.4245, 109.2302)                # titik (0,0,0): sekitar Alun-alun
SERVERS = ["https://overpass-api.de/api/interpreter",
           "https://overpass.private.coffee/api/interpreter"]
ROAD_W = {"motorway":14,"trunk":12,"primary":10,"secondary":8,"tertiary":7,"residential":5,
          "unclassified":5,"living_street":4,"service":3.5,"track":3,"footway":1.5,"path":1.2,
          "pedestrian":4,"cycleway":1.8,"steps":1.5}
COLORS = {"tanah":(0.45,0.42,0.32),"hijau":(0.22,0.42,0.16),"air":(0.10,0.28,0.45),
          "jalan":(0.09,0.09,0.10),"trotoar":(0.45,0.44,0.42),"rel":(0.20,0.14,0.10),
          "dinding":(0.80,0.74,0.64),"atap":(0.48,0.17,0.10)}

def download(bbox):
    b = ",".join(map(str, bbox))
    keys = ['building','highway','waterway','railway="rail"','natural="water"',
            'landuse~"^(grass|forest|farmland|meadow|cemetery|recreation_ground)$"',
            'leisure~"^(park|pitch|garden)$"']
    q = "[out:json][timeout:600][maxsize:536870912];(" + "".join(
        f"way[{k if '=' in k or '~' in k else chr(34)+k+chr(34)}]({b});" for k in keys
    ) + f'relation["building"]({b});relation["natural"="water"]({b}););out body geom;'
    for attempt in range(3):
        for url in SERVERS:
            try:
                req = urllib.request.Request(url, urllib.parse.urlencode({"data": q}).encode(),
                        {"User-Agent": "purwokerto-3d-builder/1.0"})
                with urllib.request.urlopen(req, timeout=900) as r:
                    data = json.load(r)
                if "remark" in data: raise RuntimeError(data["remark"])
                if data.get("elements"): return data
                raise RuntimeError("data kosong")
            except Exception as e:
                print(f"gagal {url}: {e}", file=sys.stderr)
        time.sleep(30 * (attempt + 1))
    sys.exit("Semua server Overpass gagal, coba jalankan lagi nanti.")

def project(lat, lon):
    la = math.radians(ORIGIN[0])
    mlat = 111132.92 - 559.82*math.cos(2*la) + 1.175*math.cos(4*la)
    mlon = 111412.84*math.cos(la) - 93.5*math.cos(3*la)
    return ((lon-ORIGIN[1])*mlon, (lat-ORIGIN[0])*mlat)   # timur, utara (meter)

def area(p):
    return sum(a[0]*b[1]-b[0]*a[1] for a, b in zip(p, p[1:]+p[:1])) / 2

def cross(o, a, b):
    return (a[0]-o[0])*(b[1]-o[1]) - (a[1]-o[1])*(b[0]-o[0])

def triangulate(p):
    """Ear clipping, p harus CCW."""
    idx, tris = list(range(len(p))), []
    while len(idx) > 3:
        for i in range(len(idx)):
            a, b, c = idx[i-1], idx[i], idx[(i+1) % len(idx)]
            if cross(p[a], p[b], p[c]) <= 1e-9: continue
            if any(cross(p[a],p[b],p[j]) >= 0 and cross(p[b],p[c],p[j]) >= 0 and
                   cross(p[c],p[a],p[j]) >= 0 for j in idx if j not in (a,b,c)):
                continue
            tris.append((a, b, c)); idx.pop(i); break
        else:
            return tris          # poligon rusak: pakai yang sudah jadi
    if len(idx) == 3: tris.append(tuple(idx))
    return tris

class World:
    def __init__(self, size):
        self.size, self.chunks = size, {}
    def key(self, e, n):
        return (math.floor(e/self.size), math.floor(n/self.size))
    def tri(self, key, mat, pts, uvs):
        """pts: 3 titik (timur, tinggi, utara)."""
        ox, on = key[0]*self.size, key[1]*self.size
        v = [(e-ox, h, -(n-on)) for e, h, n in pts]
        u = [v[1][i]-v[0][i] for i in range(3)]; w = [v[2][i]-v[0][i] for i in range(3)]
        nx, ny, nz = u[1]*w[2]-u[2]*w[1], u[2]*w[0]-u[0]*w[2], u[0]*w[1]-u[1]*w[0]
        l = math.sqrt(nx*nx+ny*ny+nz*nz)
        if l < 1e-9: return
        m = self.chunks.setdefault(key, {}).setdefault(mat, ([], [], []))
        m[0].extend(v); m[1].extend([(nx/l, ny/l, nz/l)]*3); m[2].extend(uvs)
    def flat(self, key, mat, ring, h):
        for t in triangulate(ring):
            self.tri(key, mat, [(ring[i][0], h, ring[i][1]) for i in t], [ring[i] for i in t])
    def wall(self, key, a, b, h, u0):
        u1 = u0 + math.dist(a, b)
        p = [(a[0],0,a[1]), (b[0],0,b[1]), (b[0],h,b[1]), (a[0],h,a[1])]
        uv = [(u0,0), (u1,0), (u1,h), (u0,h)]
        for t in ((0,1,2), (0,2,3)):
            self.tri(key, "dinding", [p[i] for i in t], [uv[i] for i in t])
        return u1

def ring_of(geom):
    pts = [project(g["lat"], g["lon"]) for g in geom if g]
    if len(pts) < 4 or math.dist(pts[0], pts[-1]) > 0.01: return None
    pts = pts[:-1]
    pts = [p for i, p in enumerate(pts) if math.dist(p, pts[i-1]) > 0.05]
    if len(pts) < 3: return None
    return pts if area(pts) > 0 else pts[::-1]

def height(t):
    for k, f in (("height", 1.0), ("building:levels", 3.2)):
        try: return max(2.5, float(str(t[k]).replace("m", "").strip()) * f)
        except (KeyError, ValueError): pass
    return {"house":4.0,"shed":2.8,"roof":3.5,"commercial":8.0,"school":7.0,"university":10.0,
            "hospital":10.0,"hotel":14.0,"mosque":8.0}.get(t.get("building"), 4.5)

def ribbon(w, mat, pts, width, h):
    dense = [pts[0]]
    for a, b in zip(pts, pts[1:]):
        d = math.dist(a, b)
        if d < 0.05: continue
        k = max(1, math.ceil(d/40))
        dense += [(a[0]+(b[0]-a[0])*i/k, a[1]+(b[1]-a[1])*i/k) for i in range(1, k+1)]
    if len(dense) < 2: return
    dirs = [((b[0]-a[0])/math.dist(a,b), (b[1]-a[1])/math.dist(a,b)) for a, b in zip(dense, dense[1:])]
    left, right, dist = [], [], [0.0]
    for i, p in enumerate(dense):
        d0, d1 = dirs[max(i-1, 0)], dirs[min(i, len(dirs)-1)]
        n0, n1 = (-d0[1], d0[0]), (-d1[1], d1[0])
        mx, my = n0[0]+n1[0], n0[1]+n1[1]
        l = math.hypot(mx, my)
        if l < 1e-6: mx, my, s = n1[0], n1[1], width/2
        else:
            mx, my = mx/l, my/l
            s = width/2 / max(0.5, mx*n1[0]+my*n1[1])
        left.append((p[0]+mx*s, p[1]+my*s)); right.append((p[0]-mx*s, p[1]-my*s))
        if i: dist.append(dist[-1] + math.dist(dense[i-1], p))
    for i in range(len(dense)-1):
        key = w.key((dense[i][0]+dense[i+1][0])/2, (dense[i][1]+dense[i+1][1])/2)
        q = [right[i], right[i+1], left[i+1], left[i]]
        uv = [(1,dist[i]), (1,dist[i+1]), (0,dist[i+1]), (0,dist[i])]
        for t in ((0,1,2), (0,2,3)):
            w.tri(key, mat, [(q[j][0], h, q[j][1]) for j in t], [uv[j] for j in t])

def build(data, size, bbox):
    w, count = World(size), {"bangunan":0, "jalan":0, "air":0, "hijau":0}
    lo, hi = project(bbox[0], bbox[1]), project(bbox[2], bbox[3])
    inside = lambda p: lo[0] <= p[0] <= hi[0] and lo[1] <= p[1] <= hi[1]
    mean = lambda r: (sum(p[0] for p in r)/len(r), sum(p[1] for p in r)/len(r))
    for el in data["elements"]:
        t = el.get("tags", {})
        geoms = [el["geometry"]] if "geometry" in el else [
            m["geometry"] for m in el.get("members", []) if m.get("role") == "outer" and m.get("geometry")]
        for g in geoms:
            ring = ring_of(g)
            line = [project(x["lat"], x["lon"]) for x in g if x]
            if "building" in t:
                if not ring or not inside(mean(ring)): continue
                key, h, u = w.key(*mean(ring)), height(t), 0.0
                for a, b in zip(ring, ring[1:]+ring[:1]): u = w.wall(key, a, b, h, u)
                w.flat(key, "atap", ring, h); count["bangunan"] += 1
            elif t.get("natural") == "water":
                if ring and inside(mean(ring)):
                    w.flat(w.key(*mean(ring)), "air", ring, 0.03); count["air"] += 1
            elif "highway" in t or "waterway" in t or t.get("railway") == "rail":
                # potong bagian di luar area
                run = []
                for p in line + [None]:
                    if p is not None and inside(p): run.append(p); continue
                    if len(run) > 1:
                        if "highway" in t:
                            c = t["highway"].replace("_link", "")
                            if c in ROAD_W:
                                walk = c in ("footway","path","pedestrian","steps","cycleway")
                                h = 0.07 if walk else 0.05 + ROAD_W[c]*0.001
                                ribbon(w, "trotoar" if walk else "jalan", run, ROAD_W[c], h); count["jalan"] += 1
                        elif "waterway" in t:
                            ribbon(w, "air", run, {"river":20,"stream":4,"canal":5}.get(t["waterway"], 1.5), 0.025)
                            count["air"] += 1
                        else:
                            ribbon(w, "rel", run, 2.5, 0.08)
                    run = []
            elif ring and inside(mean(ring)):
                w.flat(w.key(*mean(ring)), "hijau", ring, 0.015); count["hijau"] += 1
    for key in list(w.chunks):
        e, n = key[0]*size, key[1]*size
        w.flat(key, "tanah", [(e,n), (e+size,n), (e+size,n+size), (e,n+size)], 0.0)
    return w, count

def write_glb(path, name, mats, translation):
    blob, views, acc, meshes, nodes, materials = bytearray(), [], [], [], [], []
    for mat, (pos, nor, uv) in sorted(mats.items()):
        attr = {}
        for label, arr, typ in (("POSITION",pos,"VEC3"), ("NORMAL",nor,"VEC3"), ("TEXCOORD_0",uv,"VEC2")):
            raw = b"".join(struct.pack("<%df" % len(v), *v) for v in arr)
            views.append({"buffer":0,"byteOffset":len(blob),"byteLength":len(raw),"target":34962})
            a = {"bufferView":len(views)-1,"componentType":5126,"count":len(arr),"type":typ}
            if label == "POSITION":
                f = [struct.unpack("<3f", struct.pack("<3f", *v)) for v in arr]
                a["min"] = [min(c) for c in zip(*f)]; a["max"] = [max(c) for c in zip(*f)]
            blob += raw; attr[label] = len(acc); acc.append(a)
        materials.append({"name":mat,"pbrMetallicRoughness":{
            "baseColorFactor":[*COLORS[mat],1],"metallicFactor":0,"roughnessFactor":0.9}})
        meshes.append({"name":mat,"primitives":[{"attributes":attr,"material":len(materials)-1}]})
        col = "-col" if mat in ("dinding","atap","tanah") else ""   # collision otomatis di Godot
        nodes.append({"name":mat+col,"mesh":len(meshes)-1})
    nodes.append({"name":name,"translation":translation,"children":list(range(len(nodes)))})
    doc = {"asset":{"version":"2.0","copyright":"(c) OpenStreetMap contributors (ODbL)"},"scene":0,
           "scenes":[{"nodes":[len(nodes)-1]}],"nodes":nodes,"meshes":meshes,"materials":materials,
           "accessors":acc,"bufferViews":views,"buffers":[{"byteLength":len(blob)}]}
    js = json.dumps(doc, separators=(",",":")).encode(); js += b" " * (-len(js) % 4)
    blob += b"\0" * (-len(blob) % 4)
    with open(path, "wb") as f:
        f.write(struct.pack("<III", 0x46546C67, 2, 28+len(js)+len(blob)))
        f.write(struct.pack("<II", len(js), 0x4E4F534A) + js)
        f.write(struct.pack("<II", len(blob), 0x004E4942) + blob)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", help="file JSON Overpass (opsional)")
    ap.add_argument("--out", default="output")
    ap.add_argument("--chunk", type=float, default=500)
    ap.add_argument("--bbox", type=float, nargs=4, default=BBOX)
    a = ap.parse_args()
    if a.input:
        with open(a.input) as f: data = json.load(f)
    else:
        data = download(a.bbox)
    w, count = build(data, a.chunk, a.bbox)
    os.makedirs(a.out, exist_ok=True)
    manifest = {"satuan":"meter","sumbu":"Y atas, X timur, -Z utara","origin_latlon":ORIGIN,
                "atribusi":"(c) OpenStreetMap contributors (ODbL)","jumlah":count,"chunks":[]}
    for (i, j), mats in sorted(w.chunks.items()):
        name = f"chunk_{i}_{j}"
        pos = [i*a.chunk, 0, -j*a.chunk]
        write_glb(os.path.join(a.out, name+".glb"), name, mats, pos)
        manifest["chunks"].append({"file":name+".glb","posisi":pos,
                                   "segitiga":sum(len(m[0]) for m in mats.values())//3})
    with open(os.path.join(a.out, "manifest.json"), "w") as f: json.dump(manifest, f, indent=1)
    print(count, "| chunk:", len(w.chunks))

if __name__ == "__main__":
    main()
