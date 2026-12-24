"""Build a Creo-friendly STEP of the HTV (Kounotori) 1:50 display model.

Geometry follows the 3D Builds design (stand, PLC, ULC, EP, avionics, propulsion).
Each part is one solid; the assembly is a flat tree: ASM -> 6 parts.
Units: mm. Vehicle long axis = X, stand mount (vehicle axis) at z = 70.
"""
import math
import sys

from OCP.gp import gp_Pnt, gp_Dir, gp_Ax1, gp_Ax2, gp_Vec, gp_Trsf, gp_Circ, gp_Pln
from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakePolygon, BRepBuilderAPI_MakeFace,
                                BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire,
                                BRepBuilderAPI_Transform)
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet2d, BRepFilletAPI_MakeChamfer
from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol, BRepPrimAPI_MakePrism, BRepPrimAPI_MakeCylinder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse, BRepAlgoAPI_Cut
from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TopExp import TopExp_Explorer
from OCP.TopAbs import TopAbs_VERTEX, TopAbs_SOLID, TopAbs_FACE, TopAbs_EDGE
from OCP.TopoDS import TopoDS
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.BRepCheck import BRepCheck_Analyzer

R = 44.0  # hull radius
AXIS_H = 70.0


# ---------- helpers ----------
def polygon_face(pts, corners=None):
    """pts: list of (x, y, z). corners: list of radii per vertex (0 = sharp)."""
    poly = BRepBuilderAPI_MakePolygon()
    for p in pts:
        poly.Add(gp_Pnt(*p))
    poly.Close()
    face = BRepBuilderAPI_MakeFace(poly.Wire(), True).Face()
    if corners and any(c > 0 for c in corners):
        mf = BRepFilletAPI_MakeFillet2d(face)
        verts = []
        ex = TopExp_Explorer(face, TopAbs_VERTEX)
        while ex.More():
            verts.append(TopoDS.Vertex(ex.Current()))
            ex.Next()
        for p, c in zip(pts, corners):
            if c <= 0:
                continue
            for v in verts:
                q = BRep_Tool.Pnt_s(v)
                if q.Distance(gp_Pnt(*p)) < 1e-6:
                    mf.AddFillet(v, c)
                    break
        mf.Build()
        face = TopoDS.Face(mf.Shape())
    return face


def rect_xy(w, h, cx, cy, z, corner=0):
    pts = [(cx - w / 2, cy - h / 2, z), (cx + w / 2, cy - h / 2, z),
           (cx + w / 2, cy + h / 2, z), (cx - w / 2, cy + h / 2, z)]
    return polygon_face(pts, [corner] * 4)


def rect_xz(w, h, cx, cz, y, corner=0):
    pts = [(cx - w / 2, y, cz - h / 2), (cx + w / 2, y, cz - h / 2),
           (cx + w / 2, y, cz + h / 2), (cx - w / 2, y, cz + h / 2)]
    return polygon_face(pts, [corner] * 4)


def rect_yz(w, h, cy, cz, x, corner=0):
    pts = [(x, cy - w / 2, cz - h / 2), (x, cy + w / 2, cz - h / 2),
           (x, cy + w / 2, cz + h / 2), (x, cy - w / 2, cz + h / 2)]
    return polygon_face(pts, [corner] * 4)


def circle_wire(center, normal, d):
    c = gp_Circ(gp_Ax2(gp_Pnt(*center), gp_Dir(*normal)), d / 2)
    return BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(c).Edge()).Wire()


def circle_face(center, normal, d):
    return BRepBuilderAPI_MakeFace(circle_wire(center, normal, d), True).Face()


def prism(face, vec):
    return BRepPrimAPI_MakePrism(face, gp_Vec(*vec)).Shape()


def revolve_x(face):
    return BRepPrimAPI_MakeRevol(face, gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(1, 0, 0)), 2 * math.pi).Shape()


def fuse(a, *others):
    s = a
    for b in others:
        s = BRepAlgoAPI_Fuse(s, b).Shape()
    return s


def cut(a, *tools):
    s = a
    for b in tools:
        s = BRepAlgoAPI_Cut(s, b).Shape()
    return s


def rot_x(shape, deg):
    t = gp_Trsf()
    t.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(1, 0, 0)), math.radians(deg))
    return BRepBuilderAPI_Transform(shape, t, True).Shape()


def spin_x(shape, count):
    return [shape] + [rot_x(shape, 360.0 * k / count) for k in range(1, count)]


def clean(shape):
    u = ShapeUpgrade_UnifySameDomain(shape, True, True, False)
    u.Build()
    return u.Shape()


def wrapped_panels(r, depth, x_centers, s_centers, w, h):
    """Recesses bent round the hull (cylinder about X), like cut(..., wrap: hull.side).
    Sketch y (arc length) -> angle; angle 0 is the -Y side (front), positive toward +Z."""
    tools = []
    dth = h / r
    for cx in x_centers:
        for s in s_centers:
            th0 = s / r - dth / 2
            # Ax2 at panel start, main dir +X, ref dir rotated from -Y by th0 about +X
            ref = gp_Dir(0, -math.cos(th0), -math.sin(th0))
            ax = gp_Ax2(gp_Pnt(cx - w / 2, 0, 0), gp_Dir(1, 0, 0), ref)
            outer = BRepPrimAPI_MakeCylinder(ax, r + 1.0, w, dth).Shape()
            tools.append(outer)
    inner = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(-500, 0, 0), gp_Dir(1, 0, 0)), r - depth, 1000).Shape()
    sectors = fuse(*tools) if len(tools) > 1 else tools[0]
    return cut(sectors, inner)


def grid(center, count, step):
    (cx, cy), (nx, ny), (sx, sy) = center, count, step
    xs = [cx + (i - (nx - 1) / 2) * sx for i in range(nx)]
    ys = [cy + (j - (ny - 1) / 2) * sy for j in range(ny)]
    return xs, ys


def solids(shape):
    n = 0
    ex = TopExp_Explorer(shape, TopAbs_SOLID)
    while ex.More():
        n += 1
        ex.Next()
    return n


def single_solid(shape):
    ex = TopExp_Explorer(shape, TopAbs_SOLID)
    sol = TopoDS.Solid(ex.Current())
    return sol


def panel_floor_faces(shape, r_floor):
    out = []
    ex = TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        f = TopoDS.Face(ex.Current())
        a = BRepAdaptor_Surface(f)
        if a.GetType() == GeomAbs_Cylinder and abs(a.Cylinder().Radius() - r_floor) < 1e-4:
            out.append(f)
        ex.Next()
    return out


# ---------- parts (each in vehicle axes; base frame at origin) ----------
PI_R = math.pi * R  # 138.23, the sketch centre of every panel row


def make_plc():
    half = polygon_face([(-32, 0, 0), (-32, 0, R), (-86, 0, R), (-94, 0, 33), (-97, 0, 23), (-97, 0, 0)],
                        [0, 0, 6, 4, 2, 0])
    hull = revolve_x(half)
    xs, ss = grid((-59, PI_R), (2, 10), (27, 27.646))
    hull = cut(hull, wrapped_panels(R, 0.4, xs, ss, 25, 25))
    cbm = prism(circle_face((-100, 0, 0), (1, 0, 0), 40), (3.5, 0, 0))
    body = fuse(hull, cbm)
    hatch = prism(rect_yz(25.4, 25.4, 0, 0, -100, 1.5), (1.2, 0, 0))
    body = cut(body, hatch)
    pod = prism(rect_xy(6, 7, -82, 0, 42, 1), (0, 0, 3.5))
    body = fuse(body, *spin_x(pod, 4))
    return clean(body), R - 0.4


def make_ulc():
    wall = 2.5
    half = polygon_face([(-32, 0, R - wall), (-32, 0, R), (38, 0, R), (38, 0, 0), (36, 0, 0), (36, 0, R - wall)])
    hull = revolve_x(half)
    xs, ss = grid((3, PI_R), (2, 12), (34, 23.04))
    hull = cut(hull, wrapped_panels(R, 0.4, xs, ss, 32, 21))
    # side opening on the -Y side: sketch on xz(50) = plane y=-50, cut 36 toward +Y
    opening = prism(rect_xz(54, 56, 3, 0, -50, 3), (0, 36, 0))
    hull = cut(hull, opening)
    rails = [prism(rect_xz(62, 2.5, 3, zc, -30), (0, 4, 0)) for zc in (56 / 2 + 2, -56 / 2 - 2)]
    body = fuse(hull, *rails)
    return clean(body), R - 0.4


def make_pallet():
    deck = rect_xz(50, 82, 3, 0, 1, 2)
    xs, zs = grid((3, 0), (4, 6), (12, 12))
    deck_s = prism(deck, (0, 3, 0))  # down: true -> +Y, y 1..4
    windows = [prism(rect_xz(10, 10, x, z, 0, 1), (0, 5, 0)) for x in xs for z in zs]
    deck_s = cut(deck_s, fuse(*windows))
    cargo = [prism(rect_xz(22, 34, -8, 2, 1, 1.5), (0, -24, 0)),
             prism(rect_xz(17, 22, 15.5, -6, 1, 1.5), (0, -24, 0))]
    frgf = prism(rect_xz(9, 9, 17, 16, 1, 1), (0, -3, 0))
    pin = prism(circle_face((17, -2, 16), (0, -1, 0), 2.5), (0, -5, 0))
    body = fuse(deck_s, *cargo, frgf, pin)
    return clean(body), None


def make_avionics():
    half = polygon_face([(38, 0, 0), (38, 0, R), (62, 0, R), (62, 0, 0)])
    hull = revolve_x(half)
    xs, ss = grid((50, PI_R), (1, 8), (22, 34.56))
    hull = cut(hull, wrapped_panels(R, 0.4, xs, ss, 20, 31))
    masts = [prism(circle_face((x, y, 42), (0, 0, 1), 2.4), (0, 0, 8)) for x, y in ((44, 6), (56, -6))]
    patch = prism(rect_xy(8, 6, 50, 12, 41, 1), (0, 0, 3.5))
    body = fuse(hull, *masts, patch)
    return clean(body), R - 0.4


def make_propulsion():
    half = polygon_face([(62, 0, 0), (62, 0, R), (96, 0, R), (96, 0, 0)], [0, 0, 1.5, 0])
    hull = revolve_x(half)
    xs, ss = grid((78, PI_R), (1, 6), (30, 46.08))
    hull = cut(hull, wrapped_panels(R, 0.4, xs, ss, 28, 42))
    c = (18, 18)  # (y, z) of the first engine
    mount = prism(circle_face((94, c[0], c[1]), (1, 0, 0), 5), (3.5, 0, 0))
    loft = BRepOffsetAPI_ThruSections(True)
    loft.AddWire(circle_wire((97, c[0], c[1]), (1, 0, 0), 4))
    loft.AddWire(circle_wire((100.5, c[0], c[1]), (1, 0, 0), 7.5))
    loft.Build()
    nozzle = loft.Shape()
    bore = prism(circle_face((100.5, c[0], c[1]), (1, 0, 0), 5.6), (-1.2, 0, 0))
    engine = cut(fuse(mount, nozzle), bore)
    pod = prism(rect_xy(6, 6, 92, 0, 42, 1), (0, 0, 3.5))
    body = fuse(hull, *spin_x(engine, 4), *spin_x(pod, 8))
    return clean(body), R - 0.4


def make_stand():
    plate = prism(rect_xy(160, 100, 0, 0, 0, 14), (0, 0, 10))
    ch = BRepFilletAPI_MakeChamfer(plate)
    ex = TopExp_Explorer(plate, TopAbs_EDGE)
    while ex.More():
        e = TopoDS.Edge(ex.Current())
        v = TopExp_Explorer(e, TopAbs_VERTEX)
        zs = []
        while v.More():
            zs.append(BRep_Tool.Pnt_s(TopoDS.Vertex(v.Current())).Z())
            v.Next()
        if all(abs(z - 10) < 1e-6 for z in zs):
            ch.Add(1.2, e)
        ex.Next()
    ch.Build()
    plate = ch.Shape()
    post = prism(circle_face((0, 0, 10), (0, 0, 1), 14), (0, 0, AXIS_H - R - 12))
    saddle = prism(rect_xz(26, 16, 0, AXIS_H - R + 2, 20), (0, -40, 0))  # both: y -20..20
    body = fuse(plate, post, saddle)
    seat = prism(circle_face((-200, 0, AXIS_H), (1, 0, 0), 2 * (R + 0.2)), (400, 0, 0))
    body = cut(body, seat)
    return clean(body), None


PARTS = [
    # key, STEP name (ASCII), Japanese name, colour (r,g,b 0..1), builder, z offset in assembly
    ("stand", "HTV_STAND", "展示台", (0x5d / 255, 0x62 / 255, 0x69 / 255), make_stand, 0.0),
    ("plc", "HTV_PLC", "与圧部 (PLC)", (0xe7 / 255, 0xe5 / 255, 0xde / 255), make_plc, AXIS_H),
    ("ulc", "HTV_ULC", "非与圧部 (ULC)", (0xe7 / 255, 0xe5 / 255, 0xde / 255), make_ulc, AXIS_H),
    ("pallet", "HTV_EP", "曝露パレット (EP)", (0xa3 / 255, 0xa8 / 255, 0xb0 / 255), make_pallet, AXIS_H),
    ("avionics", "HTV_AVIONICS", "電気モジュール", (0xe7 / 255, 0xe5 / 255, 0xde / 255), make_avionics, AXIS_H),
    ("propulsion", "HTV_PROPULSION", "推進モジュール", (0xe7 / 255, 0xe5 / 255, 0xde / 255), make_propulsion, AXIS_H),
]
ASM_NAME = "HTV_KOUNOTORI_ASM"
ASM_JP = "こうのとり(HTV)展示模型 1:50"
PANEL_RGB = (0x2f / 255, 0x3c / 255, 0x63 / 255)


def build_all():
    out = []
    for key, name, jp, rgb, fn, dz in PARTS:
        shape, r_floor = fn()
        n = solids(shape)
        ok = BRepCheck_Analyzer(shape).IsValid()
        if n != 1 or not ok:
            print(f"ERROR {name}: solids={n} valid={ok}", file=sys.stderr)
            sys.exit(1)
        sol = single_solid(shape)
        floors = panel_floor_faces(sol, r_floor) if r_floor else []
        out.append(dict(key=key, name=name, jp=jp, rgb=rgb, shape=sol, dz=dz, floors=floors))
        print(f"{name}: 1 solid, valid, panel faces={len(floors)}")
    return out


if __name__ == "__main__":
    build_all()
