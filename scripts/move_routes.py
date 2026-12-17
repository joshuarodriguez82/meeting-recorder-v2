#!/usr/bin/env python3
"""
Move a group of routes out of backend/server.py into backend/routers/<area>.py.

Used for the server.py router split. It does the move mechanically so
every area comes out the same way, and checks it is a pure move:

    python scripts/move_routes.py <area> '<path regex>' [--title "..."]

for example

    python scripts/move_routes.py recording '^/(recording|auto-record)(/|$)'

What it does, in order:

1. Picks every ``@app.<method>("<path>")`` handler in server.py whose path
   matches the regex, plus every server.py class those handlers name
   (request and response models). The matched routes must be contiguous
   in ``app.routes`` order, so registering them at one spot keeps the
   route order. If another route sits between them, the script stops and
   names it: widen or narrow the regex. A call that registers routes
   between them (an earlier area's ``register(app)``) stops it too.
2. Writes routers/<area>.py: the same imports server.py uses for the
   names the moved code needs, the models, then the handlers on a
   ``RouteTable``. Each handler gets a preamble that reads the server.py
   names it uses through ``srv()`` at call time (``svc = srv().svc``);
   see routers/__init__.py for why. That includes names server.py
   imports from the backend's own modules, so a test that patches
   ``server.<name>`` still reaches the handler; names a signature,
   decorator or moved class needs at definition time are imported. Comment lines directly above a
   moved definition move with it.
3. Rewrites server.py: removes the moved code, re-exports every moved
   name at the spot of the first moved definition (so server.py code
   that names a model keeps working and ``server.<handler>`` still
   works), and calls ``routes.register(app)`` where the first route was.
4. Checks the result: every moved function's syntax tree equals the
   original with the preamble removed, every moved class is unchanged,
   and both files parse.

It refuses to move a handler that uses a ``global`` statement, or that
reads a server.py global which other code reassigns through ``global``
(a call-time snapshot of that could go stale mid-request). Move those by
hand.

It does not run the test suite or compare the route table; do both.
"""

from __future__ import annotations

import argparse
import ast
import builtins
import re
import symtable
import sys
import textwrap
from pathlib import Path

ROUTE_METHODS = {"get", "post", "put", "patch", "delete", "websocket"}

#: Calls that add routes to the app without a decorator.
REGISTERING_CALLS = {"register", "include_router", "add_api_route",
                     "add_api_websocket_route", "add_route",
                     "add_websocket_route", "mount"}


def fail(msg: str) -> None:
    sys.exit(f"move_routes: {msg}")


def route_path(fn: ast.AST):
    """The path of an @app.<method>("...") handler, else None."""
    if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return None
    for d in fn.decorator_list:
        if (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
                and isinstance(d.func.value, ast.Name)
                and d.func.value.id == "app"
                and d.func.attr in ROUTE_METHODS
                and d.args and isinstance(d.args[0], ast.Constant)):
            return d.args[0].value
    return None


def is_app_module(module: str, backend: Path) -> bool:
    """True when ``module`` is one of the backend's own modules or
    packages (services, core, utils, config, models, ...), judged by
    what is on disk rather than a fixed list."""
    root = module.split(".")[0]
    return (backend / root).is_dir() or (backend / f"{root}.py").is_file()


def module_bindings(tree: ast.Module, backend: Path):
    """name -> kind for server.py's top-level names: 'def', 'class',
    'var', 'app_import' (imported from the backend's own modules) or
    'import' (stdlib and third-party)."""
    out = {}
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out[n.name] = "def"
        elif isinstance(n, ast.ClassDef):
            out[n.name] = "class"
        elif isinstance(n, ast.ImportFrom):
            kind = ("app_import" if n.level == 0 and n.module
                    and is_app_module(n.module, backend) else "import")
            for a in n.names:
                out[a.asname or a.name] = kind
        elif isinstance(n, ast.Import):
            for a in n.names:
                out[(a.asname or a.name).split(".")[0]] = "import"
        else:
            for x in ast.walk(n):
                if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store):
                    out.setdefault(x.id, "var")
    return out


def import_lines(tree: ast.Module, names: set) -> list:
    """The import statements server.py uses for ``names``, one per
    source statement, keeping only the names needed."""
    lines = []
    for n in tree.body:
        if isinstance(n, ast.ImportFrom) and n.level == 0:
            keep = [a for a in n.names if (a.asname or a.name) in names]
            if keep:
                parts = ", ".join(
                    a.name + (f" as {a.asname}" if a.asname else "")
                    for a in keep)
                lines.append(f"from {n.module} import {parts}")
        elif isinstance(n, ast.Import):
            for a in n.names:
                bound = (a.asname or a.name).split(".")[0]
                if bound in names:
                    lines.append(f"import {a.name}"
                                 + (f" as {a.asname}" if a.asname else ""))
    return lines


def leading_comment_start(lines: list, first: int) -> int:
    """0-based index where the comment block directly above line index
    ``first`` begins (no blank line between)."""
    i = first
    while i > 0 and lines[i - 1].lstrip().startswith("#") \
            and not lines[i - 1].startswith("# ──"):
        i -= 1
    return i


def def_start(node: ast.AST) -> int:
    """1-based first line of a definition, decorators included."""
    decos = getattr(node, "decorator_list", [])
    return min([node.lineno] + [d.lineno for d in decos])


def names_read(fn: ast.AST, src: str) -> set:
    """Globals the function reads, nested scopes included, from symtable
    on the function's own source. A name the function assigns is local,
    not global, so it never gets a preamble line."""
    seg = textwrap.dedent(ast.get_source_segment(src, fn))
    # Select the function's scope by type: from Python 3.14 (PEP 649) an
    # `__annotate__` annotation scope can come before it in the list.
    table = next(c for c in symtable.symtable(seg, "<fn>", "exec").get_children()
                 if c.get_type() == "function")
    globs = set()

    def walk(t):
        for s in t.get_symbols():
            if s.is_global() and not s.is_declared_global():
                globs.add(s.get_name())
        for c in t.get_children():
            walk(c)

    walk(table)
    return globs


def signature_names(fn: ast.AST) -> set:
    """Names evaluated at def time: decorators, annotations, defaults."""
    a = fn.args
    nodes = list(fn.decorator_list) + list(a.defaults) + list(a.kw_defaults)
    for arg in a.posonlyargs + a.args + a.kwonlyargs + [a.vararg, a.kwarg]:
        if arg is not None and arg.annotation is not None:
            nodes.append(arg.annotation)
    if fn.returns is not None:
        nodes.append(fn.returns)
    return {x.id for n in nodes if n is not None
            for x in ast.walk(n) if isinstance(x, ast.Name)}


def strip_preamble(fn: ast.AST, count: int) -> str:
    """ast.dump of ``fn`` with the first ``count`` body statements after
    the docstring removed, decorators renamed back to @app."""
    fn = ast.parse(ast.unparse(fn)).body[0]
    body = fn.body
    start = 1 if (body and isinstance(body[0], ast.Expr)
                  and isinstance(body[0].value, ast.Constant)
                  and isinstance(body[0].value.value, str)) else 0
    del body[start:start + count]
    for d in fn.decorator_list:
        if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute):
            d.func.value = ast.Name(id="app", ctx=ast.Load())
    return ast.dump(fn)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("area", help="router module name, e.g. recording")
    ap.add_argument("pattern", help="regex the route paths must match")
    ap.add_argument("--title", default="", help="router module docstring")
    ap.add_argument("--backend", type=Path,
                    default=Path(__file__).resolve().parents[1] / "backend",
                    help="backend directory (default: this repo's)")
    args = ap.parse_args()
    backend = args.backend.resolve()
    server_py, routers_dir = backend / "server.py", backend / "routers"

    if not re.fullmatch(r"[a-z][a-z0-9_]*", args.area):
        fail("area must be a lower-case identifier")
    out_path = routers_dir / f"{args.area}.py"
    if out_path.exists():
        fail(f"{out_path} already exists")

    src = server_py.read_text(encoding="utf-8")
    tree = ast.parse(src)
    lines = src.splitlines(keepends=True)
    bindings = module_bindings(tree, backend)
    rx = re.compile(args.pattern)

    routes = [n for n in tree.body if route_path(n) is not None]
    moved = [n for n in routes if rx.search(route_path(n))]
    if not moved:
        fail("no route matches the pattern")
    i0, i1 = routes.index(moved[0]), routes.index(moved[-1])
    between = [route_path(n) for n in routes[i0:i1 + 1] if n not in moved]
    if between:
        fail("the matched routes are not contiguous; these sit between "
             f"them: {between}")
    # Routes registered by a call rather than a decorator also take a
    # place in app.routes: an earlier area's `_x_routes.register(app)`,
    # or app.include_router / add_api_route. One of those between the
    # matched handlers splits them too, and registering the set at one
    # spot would reorder routes across it.
    first, last = def_start(moved[0]), moved[-1].end_lineno
    registrations = [
        ast.unparse(n.value) for n in tree.body
        if first < n.lineno < last and isinstance(n, ast.Expr)
        and isinstance(n.value, ast.Call)
        and isinstance(n.value.func, ast.Attribute)
        and n.value.func.attr in REGISTERING_CALLS]
    if registrations:
        fail("the matched routes are not contiguous; these register "
             f"routes between them: {registrations}")

    rebound = {name for x in ast.walk(tree) if isinstance(x, ast.Global)
               for name in x.names}
    classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}

    # Classes that move: those named in a handler's signature or
    # decorator (FastAPI evaluates them at def time, so the new module
    # must define them), those only the moved handlers use, and the
    # classes either kind names. Any other server.py class a handler
    # uses is read through srv() like other server.py globals.
    moved_set = set(moved)
    used_elsewhere = set()
    for n in tree.body:
        if n in moved_set:
            continue
        for x in ast.walk(n):
            if isinstance(x, ast.Name) and x.id in classes \
                    and classes[x.id] is not n:
                used_elsewhere.add(x.id)
    wanted, todo = set(), set()
    for fn in moved:
        todo |= signature_names(fn) & set(classes)
        todo |= {x.id for x in ast.walk(fn)
                 if isinstance(x, ast.Name) and x.id in classes
                 and x.id not in used_elsewhere}
    while todo:
        c = todo.pop()
        if c in wanted:
            continue
        wanted.add(c)
        todo |= {x.id for x in ast.walk(classes[c])
                 if isinstance(x, ast.Name) and x.id in classes} - wanted
    moved_classes = [n for n in tree.body if n in
                     [classes[c] for c in wanted]]
    moved_names = {n.name for n in moved} | wanted

    # Per-function preamble and the imports the new module needs.
    needed_imports, preambles = set(), {}
    for fn in moved:
        globs = names_read(fn, src)
        if any(isinstance(x, ast.Global) for x in ast.walk(fn)):
            fail(f"{fn.name} uses a global statement; move it by hand")
        body_names = {g for g in globs if not hasattr(builtins, g)}
        sig = signature_names(fn)
        # A name server.py imports from the backend's own modules is
        # read through srv() too, like server.py's own globals: tests
        # patch server.<name> for those (calendar sources, extension
        # export), and a direct import in the router would bypass the
        # patch. Stdlib and third-party names are imported directly.
        from_server = sorted(
            g for g in body_names
            if bindings.get(g) in ("def", "class", "var", "app_import")
            and g not in moved_names)
        stale = sorted(set(from_server) & rebound)
        if stale:
            fail(f"{fn.name} reads {stale}, which server.py reassigns "
                 "through `global`; a call-time snapshot could go stale")
        sig_server = sorted(
            s for s in sig if bindings.get(s) in ("def", "class", "var")
            and s not in moved_names and s != "app")
        if sig_server:
            fail(f"{fn.name}'s signature or decorator names server.py "
                 f"globals {sig_server}; move or import those first")
        preambles[fn.name] = from_server
        # Signature and decorator names are evaluated at def time, so
        # they are imported whatever their origin.
        needed_imports |= {g for g in body_names
                           if bindings.get(g) == "import"}
        needed_imports |= {g for g in sig
                           if bindings.get(g) in ("import", "app_import")}
    for c in moved_classes:
        needed_imports |= {x.id for x in ast.walk(c)
                           if isinstance(x, ast.Name)
                           and bindings.get(x.id) in ("import", "app_import")}
        bad = sorted({x.id for x in ast.walk(c) if isinstance(x, ast.Name)
                      and bindings.get(x.id) in ("def", "var")})
        if bad:
            fail(f"class {c.name} names server.py globals {bad}")

    # Source spans to cut, comment lines above each included.
    spans = []
    for n in moved_classes + moved:
        start = leading_comment_start(lines, def_start(n) - 1)
        spans.append((start, n.end_lineno, n))
    spans.sort(key=lambda s: s[0])

    # --- the new module ---------------------------------------------
    out = []
    title = args.title or f"Routes moved from server.py: {args.pattern}"
    # No `from __future__ import annotations`: server.py has none, and
    # string annotations would change how FastAPI and pydantic resolve
    # the moved signatures and models.
    wrapped = "\n".join(textwrap.wrap(title, 72))
    sep = "\n" if "\n" in wrapped else ""
    out.append(f'"""{sep}{wrapped}{sep}"""\n\n')
    imps = import_lines(tree, needed_imports)
    out.append("".join(line + "\n" for line in imps))
    out.append("\nfrom routers import RouteTable, srv\n\n"
               "routes = RouteTable()\n")
    for start, end, n in spans:
        chunk = "".join(lines[start:end])
        if n in moved:
            chunk = re.sub(r"^@app\.", "@routes.", chunk, flags=re.M)
            pre = preambles[n.name]
            if pre:
                body0 = n.body[0]
                has_doc = (isinstance(body0, ast.Expr)
                           and isinstance(body0.value, ast.Constant)
                           and isinstance(body0.value.value, str))
                # After the docstring; otherwise above the comment
                # block that introduces the first statement, so that
                # comment stays next to the code it describes.
                anchor = (body0.end_lineno if has_doc
                          else leading_comment_start(
                              lines, body0.lineno - 1)) - start
                indent = " " * n.body[0].col_offset
                insert = "".join(f"{indent}{p} = srv().{p}\n" for p in pre)
                cl = chunk.splitlines(keepends=True)
                # The anchor counts from the span start; the comment
                # lines above the def are part of the span.
                cl.insert(anchor, insert)
                chunk = "".join(cl)
        out.append("\n\n" + chunk)
    new_mod = "".join(out).rstrip("\n") + "\n"

    # --- the rewritten server.py ------------------------------------
    first_def_line = spans[0][0]
    first_route_line = leading_comment_start(lines, def_start(moved[0]) - 1)
    reexport = sorted(moved_names)
    import_block = (
        f"# Moved to routers/{args.area}.py and re-exported, so server.py code\n"
        f"# and callers that name these keep working (see routers/__init__.py).\n"
        f"from routers.{args.area} import (  # noqa: E402,F401\n"
        + "".join(f"    {name},\n" for name in reexport)
        + f"    routes as _{args.area}_routes,\n)\n"
    )
    register = (f"# Routes from routers/{args.area}.py, registered where they "
                f"used to be\n# so app.routes keeps its order.\n"
                f"_{args.area}_routes.register(app)\n")
    cut = set()
    for start, end, _ in spans:
        cut.update(range(start, end))
    new_lines = []
    for idx, line in enumerate(lines):
        if idx == first_def_line:
            new_lines.append(import_block + "\n")
        if idx == first_route_line:
            new_lines.append(register + "\n")
        if idx not in cut:
            new_lines.append(line)
    new_src = "".join(new_lines)
    new_src = re.sub(r"\n{4,}", "\n\n\n", new_src)

    # --- checks -----------------------------------------------------
    new_tree = ast.parse(new_mod)
    ast.parse(new_src)
    defs = {n.name: n for n in new_tree.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef,
                              ast.ClassDef))}
    for n in moved:
        got = strip_preamble(defs[n.name], len(preambles[n.name]))
        want = ast.dump(ast.parse(ast.unparse(n)).body[0])
        if got != want:
            fail(f"{n.name} changed beyond its preamble; nothing written")
    for c in moved_classes:
        if ast.dump(defs[c.name]) != ast.dump(c):
            fail(f"class {c.name} changed; nothing written")

    out_path.write_text(new_mod, encoding="utf-8")
    server_py.write_text(new_src, encoding="utf-8")
    print(f"moved {len(moved)} routes and {len(moved_classes)} classes "
          f"to {out_path}")


if __name__ == "__main__":
    main()
