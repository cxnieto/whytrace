const LEAVES = ["BinaryExpression", "LogicalExpression", "UnaryExpression", "ConditionalExpression", "TemplateLiteral",
  "ArrayExpression", "ObjectExpression", "AwaitExpression", "NewExpression", "NumericLiteral", "StringLiteral", "BooleanLiteral", "NullLiteral"];
const GLOBALS = new Set(["undefined", "NaN", "Infinity", "arguments"]);

/** Rewrites each expression as frame.leave(node, frame.enter(), expression), the same idea as the Python side. */
export default function whytrace({ types: t }, { file }) {
  const done = new WeakSet();
  const mark = (node) => (done.add(node), node);
  const nodes = [];

  const frameOf = (path) => {
    const owner = path.findParent((p) => p.isFunction() && p.node.whyFrame);
    return t.identifier(owner ? owner.node.whyFrame : "_why0");
  };
  const call = (path, method, args) => mark(t.callExpression(mark(t.memberExpression(mark(frameOf(path)), mark(t.identifier(method)))), args));
  const number = (n) => mark(t.numericLiteral(n));
  const string = (s) => mark(t.stringLiteral(s));

  const register = (path, kind) => {
    const { loc, start, end } = path.node;
    nodes.push([loc?.start.line ?? 0, kind ?? path.node.type, path.hub.file.code.slice(start ?? 0, end ?? 0).replace(/\s+/g, " ").slice(0, 160)]);
    return number(nodes.length - 1);
  };
  const skip = (path) =>
    done.has(path.node) || !path.node.loc || path.findParent((p) => p.isTSType() || p.isImportDeclaration() || p.isExportNamedDeclaration() && p.node.source);

  const leave = (path) => {
    if (skip(path) || (path.parentPath.isObjectProperty() && path.key === "key") || path.parentPath.isDirective() || path.parentPath.isJSXAttribute()) return;
    if (path.isUnaryExpression() && ["typeof", "delete"].includes(path.node.operator)) return;
    done.add(path.node);
    path.replaceWith(call(path, "leave", [register(path), call(path, "enter", []), path.node]));
  };

  const patternNames = (pattern) => {
    if (t.isIdentifier(pattern)) return string(pattern.name);
    if (t.isAssignmentPattern(pattern)) return patternNames(pattern.left);
    if (t.isRestElement(pattern)) return patternNames(pattern.argument);
    if (t.isArrayPattern(pattern)) return mark(t.arrayExpression(pattern.elements.map((e) => (e ? patternNames(e) : mark(t.nullLiteral())))));
    if (t.isObjectPattern(pattern))
      return mark(t.objectExpression(pattern.properties.filter((p) => t.isObjectProperty(p) && !p.computed)
        .map((p) => mark(t.objectProperty(string(p.key.name ?? String(p.key.value)), patternNames(p.value))))));
    return mark(t.nullLiteral());
  };

  const enterFunction = (path) => {
    if (path.node.whyFrame || !path.node.loc) return;
    const outer = frameOf(path);
    if (!path.get("body").isBlockStatement()) {
      const body = path.node.body;
      path.node.body = t.blockStatement([Object.assign(t.returnStatement(body), { loc: body.loc })]);
    }
    const name = `_why${path.getAncestry().filter((p) => p.isFunction()).length}`;
    path.node.whyFrame = name;
    const child = mark(t.callExpression(mark(t.memberExpression(mark(outer), mark(t.identifier("child")))), []));
    const statements = [t.variableDeclaration("const", [t.variableDeclarator(mark(t.identifier(name)), child)])];
    path.node.params.forEach((param, i) => {
      if (t.isTSParameterProperty(param)) return;
      let source = param;
      if (t.isAssignmentPattern(param)) source = param.left;
      const value = t.isIdentifier(source) ? mark(t.identifier(source.name)) : t.isObjectPattern(source) && !path.isArrowFunctionExpression()
        ? mark(t.memberExpression(mark(t.identifier("arguments")), number(i), true)) : null;
      const names = Object.values(t.getBindingIdentifiers(source)).map((id) => mark(t.objectProperty(mark(t.identifier(id.name)), mark(t.identifier(id.name)), false, true)));
      const bound = value ?? mark(t.nullLiteral());
      statements.push(t.expressionStatement(mark(t.callExpression(mark(t.memberExpression(mark(t.identifier(name)), mark(t.identifier("bind")))),
        [number(i), patternNames(source), bound, mark(t.objectExpression(names))]))));
    });
    path.get("body").unshiftContainer("body", statements);
    path.get("body").node.whyHead = statements.length;
  };

  return {
    name: "whytrace",
    visitor: {
      Program: {
        exit(path) {
          const head = [
            t.importDeclaration([t.importSpecifier(t.identifier("_whyModule"), t.identifier("moduleFrame"))], t.stringLiteral("whytrace/runtime")),
            t.variableDeclaration("const", [t.variableDeclarator(t.identifier("_why0"),
              t.callExpression(t.identifier("_whyModule"), [t.stringLiteral(file), t.valueToNode(nodes)]))]),
          ];
          path.node.body.unshift(...head);
        },
      },
      Function: { enter: enterFunction },
      Identifier(path) {
        if (done.has(path.node) || !path.isReferencedIdentifier() || GLOBALS.has(path.node.name) || skip(path)) return;
        if (path.parentPath.isObjectProperty() && path.key === "key") return;
        if (path.parentPath.isObjectProperty({ shorthand: true })) path.parent.shorthand = false;
        if (path.parentPath.isUpdateExpression() || path.parentPath.isExportSpecifier() || !path.scope.hasBinding(path.node.name)) return;
        done.add(path.node);
        path.replaceWith(call(path, "name", [register(path), string(path.node.name), path.node]));
      },
      MemberExpression(path) {
        const parent = path.parentPath;
        if (skip(path) || (parent.isAssignmentExpression() && path.key === "left") || parent.isUpdateExpression() || path.get("object").isSuper()) return;
        if (parent.isUnaryExpression({ operator: "delete" }) || path.get("property").isPrivateName()) return;
        if (parent.isCallExpression() && path.key === "callee") return;
        done.add(path.node);
        const key = path.node.computed ? path.node.property : string(path.node.property.name);
        path.replaceWith(call(path, "item", [register(path), call(path, "enter", []), path.node.object, key]));
      },
      "OptionalMemberExpression|OptionalCallExpression"(path) {
        const inner = ["object", "callee"].includes(path.key) && (path.parentPath.isOptionalMemberExpression() || path.parentPath.isOptionalCallExpression());
        if (!inner) leave(path);
      },
      CallExpression(path) {
        if (skip(path) || path.get("callee").isSuper() || path.get("callee").isImport()) return;
        done.add(path.node);
        const id = register(path), callee = path.node.callee;
        const member = t.isMemberExpression(callee) && !t.isSuper(callee.object) && !t.isPrivateName(callee.property);
        const target = member
          ? [callee.object, callee.computed ? callee.property : string(callee.property.name)]
          : [mark(t.nullLiteral()), t.isSuper(callee.object) ? callee : callee];
        if (t.isMemberExpression(callee) && !member) return;
        path.replaceWith(call(path, "leave", [id, call(path, "enter", []), call(path, member ? "method" : "call", [...(member ? target : [callee]), ...path.node.arguments])]));
      },
      VariableDeclarator(path) {
        const { init, id } = path.node;
        if (!init || done.has(path.node) || !path.node.loc || path.parentPath.parentPath.isForStatement()) return;
        done.add(path.node);
        path.node.init = call(path, "set", [patternNames(id), init]);
      },
      AssignmentExpression(path) {
        const { left, operator, right } = path.node;
        if (skip(path)) return;
        done.add(path.node);
        if (operator !== "=" && !["&&=", "||=", "??="].includes(operator) && t.isIdentifier(left)) {
          const binary = Object.assign(t.binaryExpression(operator.slice(0, -1), Object.assign(t.identifier(left.name), { loc: left.loc, start: left.start, end: left.end }), right),
            { loc: path.node.loc, start: path.node.start, end: path.node.end });
          path.node.operator = "=";
          path.node.right = call(path, "set", [string(left.name), binary]);
        } else if (operator === "=" && t.isIdentifier(left)) path.node.right = call(path, "set", [string(left.name), right]);
        else if (operator === "=" && t.isMemberExpression(left) && !t.isPrivateName(left.property))
          path.replaceWith(call(path, "store", [right, left.object, left.computed ? left.property : string(left.property.name)]));
      },
      ReturnStatement(path) {
        if (!path.node.argument || done.has(path.node) || !path.node.loc) return;
        done.add(path.node);
        path.node.argument = call(path, "ret", [path.node.argument]);
      },
      IfStatement(path) {
        if (done.has(path.node) || !path.node.loc) return;
        done.add(path.node);
        path.node.test = call(path, "cond", [path.node.test]);
      },
      ForOfStatement(path) {
        if (done.has(path.node) || !path.node.loc || !t.isVariableDeclaration(path.node.left) || path.node.await) return;
        done.add(path.node);
        done.add(path.node.left.declarations[0]);
        path.node.right = call(path, "iter", [path.node.right, patternNames(path.node.left.declarations[0].id)]);
      },
      JSXElement(path) {
        if (done.has(path.node) || !path.node.loc) return;
        done.add(path.node);
        const id = register(path, "JSX"), opening = path.node.openingElement;
        const host = t.isJSXIdentifier(opening.name) && /^[a-z]/.test(opening.name.name);
        for (const attribute of path.get("openingElement.attributes")) {
          const value = attribute.isJSXAttribute() && attribute.get("value");
          if (value && value.isJSXExpressionContainer() && !value.get("expression").isFunction())
            value.node.expression = call(path, "prop", [string(attribute.node.name.name.name ?? String(attribute.node.name.name)), value.node.expression]);
        }
        for (const child of path.get("children"))
          if (child.isJSXExpressionContainer() && !child.get("expression").isJSXEmptyExpression())
            child.node.expression = call(path, "shown", [child.node.expression]);
        if (host) opening.attributes.push(t.jsxAttribute(t.jsxIdentifier("data-why"), t.jsxExpressionContainer(call(path, "tag", []))));
        const wrapped = call(path, "element", [id, call(path, "enter", []), path.node]);
        const inJsx = path.parentPath.isJSXElement() || path.parentPath.isJSXFragment();
        path.replaceWith(inJsx ? t.jsxExpressionContainer(wrapped) : wrapped);
      },
      ...Object.fromEntries(LEAVES.map((name) => [name, leave])),
    },
  };
}
