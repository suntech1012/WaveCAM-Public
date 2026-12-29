"""Bounded positive Gerber aperture macros; no eval or execution of source.

Ucamco Gerber layered format: use unscaled macro parameters for expressions,
scale only geometric values (not rotations, exposure or vertex counts).
Only positive, exactly representable primitives admitted.
"""
import ast
import math
import operator
import re

from .model import Aperture

_BIN={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.Div:operator.truediv}


def _number(expr, variables):
    expr=expr.strip()
    if len(expr)>160 or not re.fullmatch(r"[0-9.$+\-xX*/() \t]+",expr):raise ValueError("macro expression")
    expr=re.sub(r"\$(\d{1,3})",r"v\1",expr).replace("x","*").replace("X","*")
    tree=ast.parse(expr,mode="eval")
    if sum(1 for _ in ast.walk(tree))>40:raise ValueError("macro expression limit")
    def calc(node):
        if isinstance(node,ast.Constant) and type(node.value) in (int,float):
            out=float(node.value)
        elif isinstance(node,ast.Name) and re.fullmatch(r"v\d{1,3}",node.id):
            out=variables[int(node.id[1:])]
        elif isinstance(node,ast.UnaryOp) and type(node.op) in (ast.UAdd,ast.USub):
            out=calc(node.operand)
            if isinstance(node.op,ast.USub):out=-out
        elif isinstance(node,ast.BinOp) and type(node.op) in _BIN:
            out=_BIN[type(node.op)](calc(node.left),calc(node.right))
        else:raise ValueError("unsupported macro expression")
        if not math.isfinite(out) or abs(out)>1e6:raise ValueError("macro numeric budget")
        return out
    return calc(tree.body)


def positive_macro(code,name,body,parameters,scale):
    if not body or len(body)>16384 or len(parameters)>128:return None
    variables={i:float(v) for i,v in enumerate(parameters,1)}
    if any(not math.isfinite(v) or abs(v)>1e6 for v in variables.values()):return None
    atoms=[];radius=0.
    def polygon(points,rot):
        nonlocal radius
        if len(points)<4 or points[0]!=points[-1] or not math.isfinite(rot):raise ValueError("macro polygon")
        # Removing exactly identical consecutive vertices preserves the
        # original path (including a redundantly repeated closing vertex).
        # Never snap near points or remove a nonconsecutive repeat.
        clean=[]
        for pt in points:
            if not clean or clean[-1]!=pt:clean.append(pt)
        if len(clean)<4 or clean[0]!=clean[-1] or len(set(clean[:-1]))!=len(clean)-1:
            raise ValueError("macro polygon repeated non-adjacent vertices")
        atoms.append(("P",tuple(clean),rot))
        radius=max(radius,max(math.hypot(*p) for p in points))
    try:
        records=[rec.strip() for rec in body.split("*")[1:] if rec.strip()]
        if len(records)>96:return None
        for rec in records:
            if rec.startswith(("0 ","0,","0\n")) or rec=="0":continue
            assignment=re.fullmatch(r"\$(\d{1,3})\s*=(.+)",rec)
            if assignment:
                variables[int(assignment[1])]=_number(assignment[2],variables)
                continue
            values=[_number(x,variables) for x in rec.split(",")]
            if len(values)<3 or values[1]!=1:return None  # no guessed negative/clear primitives
            kind,_,*v=values
            if kind==1 and len(v) in (3,4) and v[0]>0:
                d,x,y=(i*scale for i in v[:3]);rot=v[3] if len(v)==4 else 0.
                atoms.append(("C",d,x,y,rot))
                radius=max(radius,math.hypot(x,y)+d/2)
            elif kind==21 and len(v)==5 and min(v[:2])>0:
                w,h,x,y=(i*scale for i in v[:4]);rot=v[4]
                atoms.append(("R",w,h,x,y,rot))
                radius=max(radius,math.hypot(x,y)+math.hypot(w,h)/2)
            elif kind==20 and len(v)==6 and v[0]>0:
                width,x1,y1,x2,y2=(i*scale for i in v[:5]);rot=v[5]
                dx,dy=x2-x1,y2-y1;length=math.hypot(dx,dy)
                if length<=1e-12:return None
                hx,hy=-dy*width/(2*length),dx*width/(2*length)
                pts=[(x1+hx,y1+hy),(x2+hx,y2+hy),(x2-hx,y2-hy),(x1-hx,y1-hy)]
                polygon(pts+[pts[0]],rot)
            elif kind==4 and v and v[0].is_integer() and 3<=v[0]<=64 and len(v)==2*int(v[0])+4:
                points=[(v[i]*scale,v[i+1]*scale) for i in range(1,len(v)-1,2)]
                polygon(points,v[-1])
            else:return None
            if len(atoms)>24:return None
        if not atoms or not 0<radius<=500:return None
        return Aperture(code,"MACRO",2*radius,macro_name=name,macro_geometry=tuple(atoms))
    except (SyntaxError,ValueError,KeyError,ArithmeticError,IndexError,RecursionError):
        return None
