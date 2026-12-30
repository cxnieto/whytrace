"""Rewrites a module so that every expression reports its value and what it was computed from."""

import ast
import builtins
import importlib.machinery
import sys
from pathlib import Path

from .runtime import NODES, Node

RAW_CALLS = {"super", "locals", "globals", "vars", "eval", "exec", "dir", "breakpoint"}
BUILTINS = set(dir(builtins))
JUMPS = (ast.Return, ast.Raise, ast.Continue, ast.Break)


def _names(target):
    if isinstance(target, ast.Name):
        return target.id
    if isinstance(target, ast.Tuple | ast.List):
        return tuple(_names(t.value if isinstance(t, ast.Starred) else t) for t in target.elts)
    return None


def _assigned(statements):
    names, objects = set(), set()
    for statement in statements:
        for node in ast.walk(statement):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                names.add(node.id)
            elif isinstance(node, ast.Subscript | ast.Attribute) and isinstance(node.value, ast.Name):
                if isinstance(node.ctx, ast.Store) or isinstance(node, ast.Attribute):
                    objects.add(node.value.id)
    return names, objects - names


class Rewriter(ast.NodeTransformer):
    def __init__(self, path, source):
        self.path, self.source = path, source
        self.depth, self.klass, self.in_class_body = 0, None, False
        self.controls = []
        self.shadowed = {n.id for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}

    def register(self, node, kind=None):
        text = ast.get_source_segment(self.source, node) or ""
        NODES.append(Node(self.path, node.lineno, node.col_offset, kind or type(node).__name__, " ".join(text.split())[:160]))
        return ast.Constant(len(NODES) - 1)

    @property
    def frame(self):
        return ast.Name(f"_why{self.depth}", ast.Load())

    def do(self, method, *args):
        return ast.Call(ast.Attribute(self.frame, method, ast.Load()), list(args), [])

    def leave(self, node, value, method="leave"):
        return self.do(method, self.register(node), self.do("enter"), value)

    def mangle(self, name):
        private = self.klass and name.startswith("__") and not name.endswith("__")
        return ast.Constant(f"_{self.klass.lstrip('_')}{name}" if private else name)

    def ctrl(self):
        return ast.Tuple([ast.Constant(c) for c in self.controls], ast.Load())

    def simple(self, node):
        nid = self.register(node)
        return self.do("leave", nid, self.do("enter"), self.generic_visit(node))

    visit_BinOp = visit_UnaryOp = visit_Compare = visit_BoolOp = visit_IfExp = simple
    visit_Set = visit_Await = simple

    def visit_List(self, node):
        return self.simple(node) if isinstance(node.ctx, ast.Load) else self.generic_visit(node)

    visit_Tuple = visit_List

    def visit_Constant(self, node):
        return self.leave(node, node)

    def visit_JoinedStr(self, node):
        nid = self.register(node)
        for part in node.values:
            if isinstance(part, ast.FormattedValue):
                part.value = self.visit(part.value)
        return self.do("leave", nid, self.do("enter"), node)

    visit_TemplateStr = lambda self, node: node

    def visit_Name(self, node):
        if not isinstance(node.ctx, ast.Load) or (node.id in BUILTINS and node.id not in self.shadowed):
            return node
        return self.do("name", self.register(node), ast.Constant(node.id), node)

    def visit_Attribute(self, node):
        if not isinstance(node.ctx, ast.Load):
            return self.generic_visit(node)
        return self.do("attr", self.register(node), self.do("enter"), self.visit(node.value), self.mangle(node.attr))

    def key(self, node):
        if isinstance(node, ast.Slice):
            parts = [self.visit(p) if p else ast.Constant(None) for p in (node.lower, node.upper, node.step)]
            return ast.Call(ast.Name("slice", ast.Load()), parts, [])
        if isinstance(node, ast.Tuple) and any(isinstance(e, ast.Slice) for e in node.elts):
            return ast.Tuple([self.key(e) for e in node.elts], ast.Load())
        return self.visit(node)

    def visit_Subscript(self, node):
        if not isinstance(node.ctx, ast.Load):
            return self.generic_visit(node)
        return self.do("item", self.register(node), self.do("enter"), self.visit(node.value), self.key(node.slice))

    def visit_Dict(self, node):
        return self.simple(node)

    def visit_Call(self, node):
        if isinstance(node.func, ast.Name) and node.func.id in RAW_CALLS:
            return node
        nid = self.register(node)
        call = ast.Call(
            ast.Attribute(self.frame, "call", ast.Load()),
            [self.visit(node.func), *[self.visit(a) for a in node.args]],
            [ast.keyword(k.arg, self.visit(k.value)) for k in node.keywords],
        )
        return self.do("leave", nid, self.do("enter"), call)

    def visit_Lambda(self, node):
        outer = self.frame
        params = [a.arg for a in ast.walk(node.args) if isinstance(a, ast.arg)]
        node.args.defaults = [self.visit(d) for d in node.args.defaults]
        self.depth += 1
        body = self.do("ret", self.visit(node.body), ast.Tuple([], ast.Load()))
        inner = ast.Lambda(ast.arguments([], [ast.arg(self.frame.id)], None, [], [], None, []), body)
        self.depth -= 1
        local = ast.Dict([ast.Constant(p) for p in params], [ast.Name(p, ast.Load()) for p in params])
        node.body = ast.Call(inner, [ast.Call(ast.Attribute(outer, "child", ast.Load()), [local], [])], [])
        return node

    def comprehension(self, node):
        nid = self.register(node)
        for gen in node.generators:
            gen.iter = self.do("iter", self.visit(gen.iter), ast.Constant(_names(gen.target)))
            gen.ifs = [self.visit(i) for i in gen.ifs]
        if isinstance(node, ast.DictComp):
            node.key, node.value = self.visit(node.key), self.do("elt", nid, self.visit(node.value))
        else:
            node.elt = self.do("elt", nid, self.visit(node.elt))
        return self.do("leave", nid, self.do("enter", nid), node)

    visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = comprehension

    def visit_Assign(self, node):
        value = self.visit(node.value)
        if self.in_class_body:
            node.value = value
            return node
        if len(node.targets) == 1:
            return self.store(node.targets[0], value)
        temp = ast.Name("_why_t", ast.Load())
        out = [ast.Assign([ast.Name("_why_t", ast.Store())], self.do("keep", value))]
        for target in node.targets:
            out.append(self.store(target, self.do("again", temp)))
        return out

    def store(self, target, value):
        if isinstance(target, ast.Attribute):
            return ast.Expr(self.do("setattr", value, self.visit(target.value), self.mangle(target.attr), self.ctrl()))
        if isinstance(target, ast.Subscript):
            return ast.Expr(self.do("setitem", value, self.visit(target.value), self.key(target.slice), self.ctrl()))
        return ast.Assign([target], self.do("set", ast.Constant(_names(target)), value, self.ctrl()))

    def visit_AnnAssign(self, node):
        if node.value:
            node.value = self.visit(node.value)
            if not self.in_class_body and isinstance(node.target, ast.Name):
                node.value = self.do("set", ast.Constant(node.target.id), node.value, self.ctrl())
        return node

    def visit_AugAssign(self, node):
        nid, op, target = self.register(node, "BinOp"), ast.Constant(type(node.op).__name__), node.target
        if isinstance(target, ast.Name):
            load = self.visit(ast.copy_location(ast.Name(target.id, ast.Load()), target))
            value = self.do("aug", nid, self.do("enter"), load, self.visit(node.value), op)
            return ast.Assign([target], self.do("set", ast.Constant(target.id), value, self.ctrl()))
        owner, key = ast.Name("_why_o", ast.Load()), ast.Name("_why_k", ast.Load())
        is_item = isinstance(target, ast.Subscript)
        load = self.do("item" if is_item else "attr", self.register(target), self.do("enter"), owner, key)
        value = self.do("aug", nid, self.do("enter"), load, self.visit(node.value), op)
        return [
            ast.Assign([ast.Name("_why_o", ast.Store())], self.visit(target.value)),
            ast.Assign([ast.Name("_why_k", ast.Store())], self.key(target.slice) if is_item else self.mangle(target.attr)),
            ast.Expr(self.do("setitem" if is_item else "setattr", value, owner, key, self.ctrl())),
        ]

    def visit_Return(self, node):
        if node.value:
            node.value = self.do("ret", self.visit(node.value), self.ctrl())
        return node

    def visit_NamedExpr(self, node):
        node.value = self.do("set", ast.Constant(node.target.id), self.visit(node.value), self.ctrl())
        return node

    def block(self, statements):
        start, out = len(self.controls), []
        for statement in statements:
            jumps = isinstance(statement, ast.If) and any(isinstance(n, JUMPS) for n in ast.walk(statement))
            result = self.visit(statement)
            out += result if isinstance(result, list) else [result]
            if jumps:
                self.controls.append(statement.why_test)
        del self.controls[start:]
        return out

    def visit_If(self, node):
        names, objects = _assigned(node.body + node.orelse)
        nid = self.register(node.test, "Condition")
        node.why_test = nid.value
        node.test = self.do("cond", nid, self.visit(node.test))
        self.controls.append(nid.value)
        node.body, node.orelse = self.block(node.body), self.block(node.orelse) if node.orelse else []
        self.controls.pop()
        if self.in_class_body or not (names or objects):
            return node
        return [node, ast.Expr(self.do("maybe", nid, ast.Constant(tuple(sorted(names))), ast.Constant(tuple(sorted(objects)))))]

    def visit_While(self, node):
        nid = self.register(node.test, "Condition")
        node.test = self.do("cond", nid, self.visit(node.test))
        self.controls.append(nid.value)
        node.body = self.block(node.body)
        self.controls.pop()
        node.orelse = self.block(node.orelse)
        return node

    def visit_For(self, node):
        node.iter = self.do("iter", self.visit(node.iter), ast.Constant(_names(node.target)))
        node.body, node.orelse = self.block(node.body), self.block(node.orelse)
        return node

    def visit_AsyncFor(self, node):
        node.iter = self.visit(node.iter)
        node.body, node.orelse = self.block(node.body), self.block(node.orelse)
        return node

    def visit_With(self, node):
        bound = []
        for item in node.items:
            item.context_expr = self.do("context", self.visit(item.context_expr))
            if isinstance(item.optional_vars, ast.Name):
                name = item.optional_vars.id
                bound.append(ast.Expr(self.do("alias", ast.Constant(name), ast.Name(name, ast.Load()))))
        node.body = bound + self.block(node.body)
        return node

    visit_AsyncWith = visit_With

    def visit_Try(self, node):
        node.body = self.block(node.body)
        for handler in node.handlers:
            nid = self.register(handler, "Except")
            self.controls.append(nid.value)
            handler.body = [ast.Expr(self.do("caught", nid)), *self.block(handler.body)]
            self.controls.pop()
        node.orelse, node.finalbody = self.block(node.orelse), self.block(node.finalbody)
        return node

    visit_TryStar = visit_Try

    def visit_Match(self, node):
        node.subject = self.visit(node.subject)
        for case in node.cases:
            case.guard = self.visit(case.guard) if case.guard else None
            case.body = self.block(case.body)
        return node

    def function(self, node):
        outer = self.frame
        node.decorator_list = list(node.decorator_list)
        args = [*node.args.posonlyargs, *node.args.args]
        defaults = dict(zip([a.arg for a in args[len(args) - len(node.args.defaults) :]], node.args.defaults, strict=True))
        defaults |= {a.arg: d for a, d in zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True) if d}
        plain = {name: self.register(d) for name, d in defaults.items() if isinstance(d, ast.Constant)}
        params = [a.arg for a in [*args, *node.args.kwonlyargs, node.args.vararg, node.args.kwarg] if a]
        saved = self.controls, self.in_class_body
        self.controls, self.in_class_body = [], False
        self.depth += 1
        head = [ast.Assign([ast.Name(self.frame.id, ast.Store())], ast.Call(ast.Attribute(outer, "child", ast.Load()), [], []))]
        head += [
            ast.Assign(
                [ast.Name(p, ast.Store())],
                self.do("bind", ast.Constant(p), ast.Name(p, ast.Load()), plain.get(p, ast.Constant(None))),
            )
            for p in params
        ]
        doc = node.body[:1] if ast.get_docstring(node, clean=False) is not None else []
        body = self.block(node.body[len(doc) :])
        keep = [s for s in body if isinstance(s, ast.Global | ast.Nonlocal)]
        node.body = doc + keep + head + [s for s in body if s not in keep]
        self.depth -= 1
        self.controls, self.in_class_body = saved
        return node

    visit_FunctionDef = visit_AsyncFunctionDef = function

    def visit_ClassDef(self, node):
        saved = self.klass, self.in_class_body
        self.klass, self.in_class_body = node.name, True
        doc = node.body[:1] if ast.get_docstring(node, clean=False) is not None else []
        node.body = doc + [self.visit(s) for s in node.body[len(doc) :]]
        node.body = [s for item in node.body for s in (item if isinstance(item, list) else [item])]
        self.klass, self.in_class_body = saved
        return node

    def visit_Module(self, node):
        doc = node.body[:1] if ast.get_docstring(node, clean=False) is not None else []
        rest = node.body[len(doc) :]
        future = [s for s in rest if isinstance(s, ast.ImportFrom) and s.module == "__future__"]
        head = ast.parse("import whytrace.runtime as _why_rt\n_why0 = _why_rt.module_frame()").body
        node.body = doc + future + head + self.block([s for s in rest if s not in future])
        return node


def compile_source(source, path):
    tree = Rewriter(path, source).visit(ast.parse(source))
    return compile(ast.fix_missing_locations(tree), path, "exec")


class Loader(importlib.machinery.SourceFileLoader):
    def get_code(self, fullname):
        path = self.get_filename(fullname)
        return compile_source(Path(path).read_text(encoding="utf-8"), path)


class Finder(importlib.machinery.PathFinder):
    prefixes = set()

    @classmethod
    def find_spec(cls, name, path=None, target=None):
        if not any(name == p or name.startswith(p + ".") for p in cls.prefixes):
            return None
        spec = super().find_spec(name, path, target)
        if spec and isinstance(spec.loader, importlib.machinery.SourceFileLoader):
            spec.loader = Loader(spec.loader.name, spec.loader.path)
        return spec


def install(*packages):
    """Trace these packages. Call it before importing them."""
    Finder.prefixes |= set(packages)
    if Finder not in sys.meta_path:
        sys.meta_path.insert(0, Finder)
