"""Read a STEP back with Open CASCADE and print its tree, solids, names and size."""
import re
import sys

from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.XCAFApp import XCAFApp_Application
from OCP.TDocStd import TDocStd_Document
from OCP.TCollection import TCollection_ExtendedString
from OCP.XCAFDoc import XCAFDoc_DocumentTool
from OCP.collections import Sequence_TDF_Label as TDF_LabelSequence
from OCP.TDF import TDF_Label
from OCP.TDataStd import TDataStd_Name
from OCP.IFSelect import IFSelect_RetDone
from OCP.TopExp import TopExp_Explorer
from OCP.TopAbs import TopAbs_SOLID, TopAbs_FACE
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.GProp import GProp_GProps
from OCP.BRepGProp import BRepGProp
from OCP.Interface import Interface_Static


def name_of(lab):
    attr = TDataStd_Name()
    if lab.FindAttribute(TDataStd_Name.GetID_s(), attr):
        return attr.Get().ToExtString()
    return "?"


def count(shape, kind):
    n, ex = 0, TopExp_Explorer(shape, kind)
    while ex.More():
        n += 1
        ex.Next()
    return n


def decode_p21(s):
    def x2(m):
        h = m.group(1)
        return "".join(chr(int(h[i:i + 4], 16)) for i in range(0, len(h), 4))
    return re.sub(r"\\X2\\([0-9A-F]*)\\X0\\", x2, s)


path = sys.argv[1]
app = XCAFApp_Application.GetApplication_s()
doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
app.InitDocument(doc)
r = STEPCAFControl_Reader()
r.SetNameMode(True)
r.SetColorMode(True)
assert r.ReadFile(path) == IFSelect_RetDone, "read failed"
assert r.Transfer(doc), "transfer failed"
st = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
roots = TDF_LabelSequence()
st.GetFreeShapes(roots)
print(f"file: {path}")
print(f"length unit read: {Interface_Static.CVal_s('xstep.cascade.unit')}")
print(f"top-level shapes: {roots.Length()}")
for i in range(1, roots.Length() + 1):
    root = roots.Value(i)
    comps = TDF_LabelSequence()
    st.GetComponents_s(root, comps, False)
    print(f"[ASM] {name_of(root)}  components={comps.Length()} assembly={st.IsAssembly_s(root)}")
    for j in range(1, comps.Length() + 1):
        c = comps.Value(j)
        ref = TDF_Label()
        st.GetReferredShape_s(c, ref)
        shp = st.GetShape_s(ref)
        sub = TDF_LabelSequence()
        st.GetComponents_s(ref, sub, False)
        loc = st.GetLocation_s(c).Transformation().TranslationPart()
        g = GProp_GProps()
        BRepGProp.VolumeProperties_s(shp, g)
        print(f"   - {name_of(ref):16s} inst={name_of(c):18s} solids={count(shp, TopAbs_SOLID)} "
              f"faces={count(shp, TopAbs_FACE):4d} subassembly={sub.Length() > 0} "
              f"at=({loc.X():.1f},{loc.Y():.1f},{loc.Z():.1f}) vol={g.Mass():.0f} mm3")
    whole = st.GetShape_s(root)
    bb = Bnd_Box()
    BRepBndLib.Add_s(whole, bb)
    a, b = bb.CornerMin(), bb.CornerMax(); x0, y0, z0, x1, y1, z1 = a.X(), a.Y(), a.Z(), b.X(), b.Y(), b.Z()
    print(f"   bbox x {x0:.1f}..{x1:.1f}  y {y0:.1f}..{y1:.1f}  z {z0:.1f}..{z1:.1f}  (mm)")

# Raw text checks: schema, Japanese strings, user defined attributes
txt = open(path, encoding="ascii").read()
print("schema:", re.search(r"FILE_SCHEMA\(\(\s*'([^']*)'", txt).group(1))
print("non-ASCII bytes:", sum(1 for ch in txt if ord(ch) > 127))
for m in re.finditer(r"#\d+=PRODUCT\('([^']*)','([^']*)','([^']*)'", txt):
    print(f"   PRODUCT id={m.group(1)}  name={decode_p21(m.group(2))}  description={decode_p21(m.group(3))}")
udas = re.findall(r"DESCRIPTIVE_REPRESENTATION_ITEM\('JP_NAME','([^']*)'\)", txt)
print("JP_NAME attributes:", [decode_p21(u) for u in udas])
print("SI_UNIT length:", re.findall(r"SI_UNIT\((\.\w+\.),\.METRE\.\)", txt)[:1])
