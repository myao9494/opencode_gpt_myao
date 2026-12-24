"""Write the HTV assembly to STEP (AP214 / AP242) with a flat, Creo-friendly tree,
then add Japanese names in ISO 10303-21 \\X2\\ form."""
import re
import sys

from OCP.XCAFApp import XCAFApp_Application
from OCP.TDocStd import TDocStd_Document
from OCP.TCollection import TCollection_ExtendedString
from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ColorSurf
from OCP.TDataStd import TDataStd_Name
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.Interface import Interface_Static
from OCP.TopLoc import TopLoc_Location
from OCP.gp import gp_Trsf, gp_Vec
from OCP.IFSelect import IFSelect_RetDone

import build_htv as B


def encode_p21(s):
    """ISO 10303-21 string body: ASCII kept, other chars as \\X2\\hhhh...\\X0\\."""
    out, buf = [], []
    for ch in s:
        if 0x20 <= ord(ch) < 0x7f:
            if buf:
                out.append("\\X2\\" + "".join(f"{ord(c):04X}" for c in buf) + "\\X0\\")
                buf = []
            out.append({"'": "''", "\\": "\\\\"}.get(ch, ch))
        else:
            if ord(ch) > 0xFFFF:
                raise ValueError("outside BMP")
            buf.append(ch)
    if buf:
        out.append("\\X2\\" + "".join(f"{ord(c):04X}" for c in buf) + "\\X0\\")
    return "".join(out)


def make_doc(parts):
    app = XCAFApp_Application.GetApplication_s()
    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    app.InitDocument(doc)
    st = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    ct = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
    asm = st.NewShape()
    TDataStd_Name.Set_s(asm, TCollection_ExtendedString(B.ASM_NAME))
    panel_col = Quantity_Color(*B.PANEL_RGB, Quantity_TOC_RGB)
    for p in parts:
        lab = st.AddShape(p["shape"], False)
        TDataStd_Name.Set_s(lab, TCollection_ExtendedString(p["name"]))
        ct.SetColor(lab, Quantity_Color(*p["rgb"], Quantity_TOC_RGB), XCAFDoc_ColorSurf)
        for f in p["floors"]:
            sub = st.AddSubShape(lab, f)
            if not sub.IsNull():
                ct.SetColor(sub, panel_col, XCAFDoc_ColorSurf)
        t = gp_Trsf()
        t.SetTranslation(gp_Vec(0, 0, p["dz"]))
        comp = st.AddComponent(asm, lab, TopLoc_Location(t))
        TDataStd_Name.Set_s(comp, TCollection_ExtendedString(p["name"] + "-1"))
    st.UpdateAssemblies()
    return doc


def write(doc, path, schema):
    Interface_Static.SetCVal_s("write.step.schema", schema)
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    Interface_Static.SetIVal_s("write.step.assembly", 1)
    Interface_Static.SetCVal_s("write.step.product.name", B.ASM_NAME)
    w = STEPCAFControl_Writer()
    w.SetColorMode(True)
    w.SetNameMode(True)
    w.SetLayerMode(False)
    if not w.Transfer(doc, STEPControl_AsIs):
        sys.exit("transfer failed")
    if w.Write(path) != IFSelect_RetDone:
        sys.exit("write failed")


ENT = re.compile(r"#(\d+)\s*=\s*(.*?);\s*$", re.S)


def postprocess(path, jp_by_name, mode, header_name):
    """mode 'attr': keep ASCII name, put Japanese in PRODUCT.description and a user defined attribute.
       mode 'name': put Japanese in PRODUCT.name (id stays ASCII)."""
    txt = open(path, encoding="ascii").read()
    head, data = txt.split("DATA;", 1)
    body, tail = data.rsplit("ENDSEC;", 1)
    # split entities on ';' at line ends (OCCT writes one entity per statement)
    stmts = [s for s in re.split(r";\s*\n", body) if s.strip()]
    ents = {}
    order = []
    for s in stmts:
        m = re.match(r"\s*#(\d+)\s*=\s*(.*)", s, re.S)
        ents[int(m.group(1))] = m.group(2).strip()
        order.append(int(m.group(1)))
    nxt = max(ents) + 1
    prod_ids = {}
    for i, e in ents.items():
        m = re.match(r"PRODUCT\s*\(\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*,(.*)\)\s*$", e, re.S)
        if m and m.group(1) in jp_by_name:
            pid, pname, _desc, rest = m.groups()
            jp = encode_p21(jp_by_name[pid])
            if mode == "attr":
                ents[i] = f"PRODUCT('{pid}','{pname}','{jp}',{rest})"
            else:
                ents[i] = f"PRODUCT('{pid}','{jp}','',{rest})"
            prod_ids[i] = pid
    if len(prod_ids) != len(jp_by_name):
        sys.exit(f"products found {len(prod_ids)} expected {len(jp_by_name)}")
    added = []
    if mode == "attr":
        # PDF -> product, PD -> PDF
        pdf_of = {}
        for i, e in ents.items():
            m = re.match(r"PRODUCT_DEFINITION_FORMATION\w*\s*\(.*#(\d+)\s*\)\s*$", e, re.S)
            if m and int(m.group(1)) in prod_ids:
                pdf_of[i] = int(m.group(1))
        pd_of = {}
        for i, e in ents.items():
            m = re.match(r"PRODUCT_DEFINITION\s*\(\s*'[^']*'\s*,\s*'[^']*'\s*,\s*#(\d+)\s*,", e, re.S)
            if m and int(m.group(1)) in pdf_of:
                pd_of[i] = pdf_of[int(m.group(1))]
        if len(pd_of) != len(prod_ids):
            sys.exit(f"product definitions found {len(pd_of)}")
        ctx = nxt
        added.append((ctx, "REPRESENTATION_CONTEXT('user defined attributes','')"))
        nxt += 1
        for pd, prod in sorted(pd_of.items()):
            jp = encode_p21(jp_by_name[prod_ids[prod]])
            a, b, c, d = nxt, nxt + 1, nxt + 2, nxt + 3
            nxt += 4
            added += [
                (a, f"PROPERTY_DEFINITION('user defined attributes','',#{pd})"),
                (b, f"PROPERTY_DEFINITION_REPRESENTATION(#{a},#{c})"),
                (c, f"REPRESENTATION('user defined attributes',(#{d}),#{ctx})"),
                (d, f"DESCRIPTIVE_REPRESENTATION_ITEM('JP_NAME','{jp}')"),
            ]
    # header: readable file name and originating system
    head = re.sub(r"FILE_NAME\('[^']*'", f"FILE_NAME('{header_name}'", head, count=1)
    lines = [f"#{i}={ents[i]};" for i in order] + [f"#{i}={e};" for i, e in added]
    out = head + "DATA;\n" + "\n".join(lines) + "\nENDSEC;" + tail
    out.encode("ascii")  # must stay pure ASCII
    open(path, "w", encoding="ascii", newline="\n").write(out)


if __name__ == "__main__":
    outdir = sys.argv[1]
    parts = B.build_all()
    jp = {p["name"]: p["jp"] for p in parts}
    jp[B.ASM_NAME] = B.ASM_JP
    doc = make_doc(parts)
    jobs = [
        ("htv_kounotori_ap214.stp", "AP214IS", "attr"),
        ("htv_kounotori_ap242.stp", "AP242DIS", "attr"),
        ("htv_kounotori_ap214_jpname.stp", "AP214IS", "name"),
    ]
    for fn, schema, mode in jobs:
        path = f"{outdir}/{fn}"
        write(doc, path, schema)
        postprocess(path, jp, mode, fn)
        print("wrote", path)
