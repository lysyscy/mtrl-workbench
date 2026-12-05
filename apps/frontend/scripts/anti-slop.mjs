const assertions = new Set(['TSAsExpression', 'TSTypeAssertion']);
const skipKeys = new Set(['parent', 'loc', 'range', 'start', 'end']);

function isStringCall(node) {
  return node?.type === 'CallExpression' && node.callee?.type === 'Identifier' && node.callee.name === 'String' && node.arguments?.length === 1;
}

function typeofObject(node) {
  if (node?.type !== 'BinaryExpression') return null;
  const negated = node.operator === '!==' || node.operator === '!=';
  if (!negated && node.operator !== '===' && node.operator !== '==') return null;
  const unary = node.left?.type === 'UnaryExpression' && node.left.operator === 'typeof' ? node.left
    : node.right?.type === 'UnaryExpression' && node.right.operator === 'typeof' ? node.right : null;
  const literal = unary === node.left ? node.right : node.left;
  if (!unary || unary.argument?.type !== 'Identifier' || literal?.type !== 'Literal') return null;
  if (literal.value !== 'object' && literal.value !== 'function') return null;
  return { branch: negated ? 'alternate' : 'consequent', names: new Set([unary.argument.name]) };
}

function combine(left, right, operator) {
  if (operator === '||') {
    if (!left || !right || left.branch !== right.branch) return null;
    return { branch: left.branch, names: new Set([...left.names, ...right.names]) };
  }
  const known = [left, right].filter(Boolean);
  if (!known.length || known.some(item => item.branch !== known[0].branch)) return null;
  return { branch: known[0].branch, names: new Set(known.flatMap(item => [...item.names])) };
}

function classify(test) {
  if (!test) return null;
  if (test.type === 'ParenthesizedExpression' || test.type === 'ChainExpression') return classify(test.expression);
  const direct = typeofObject(test);
  if (direct) return direct;
  if (test.type === 'LogicalExpression' && (test.operator === '||' || test.operator === '&&')) {
    return combine(classify(test.left), classify(test.right), test.operator);
  }
  if (test.type === 'UnaryExpression' && test.operator === '!') {
    const inner = classify(test.argument);
    if (!inner) return null;
    return { branch: inner.branch === 'consequent' ? 'alternate' : 'consequent', names: inner.names };
  }
  return null;
}

function references(node, names, seen = new Set()) {
  if (!node || typeof node !== 'object' || seen.has(node)) return false;
  seen.add(node);
  if (node.type === 'FunctionExpression' || node.type === 'ArrowFunctionExpression' || node.type === 'FunctionDeclaration') return false;
  if (node.type === 'Identifier') return names.has(node.name);
  return Object.entries(node).some(([key, value]) => !skipKeys.has(key) &&
    (Array.isArray(value) ? value.some(child => references(child, names, seen)) : references(value, names, seen)));
}

function stringCalls(node, found = [], seen = new Set()) {
  if (!node || typeof node !== 'object' || seen.has(node)) return found;
  seen.add(node);
  if (node.type === 'FunctionExpression' || node.type === 'ArrowFunctionExpression' || node.type === 'FunctionDeclaration') return found;
  if (isStringCall(node)) found.push(node);
  for (const [key, value] of Object.entries(node)) {
    if (skipKeys.has(key)) continue;
    if (Array.isArray(value)) value.forEach(child => stringCalls(child, found, seen));
    else if (value?.type) stringCalls(value, found, seen);
  }
  return found;
}

export default {
  meta: { name: 'anti-slop' },
  rules: {
    'no-double-assertion': {
      create(context) {
        function check(node) {
          if (assertions.has(node.expression.type)) {
            context.report({ node, message: 'Validate the value or construct the target type directly.' });
          }
        }
        return { TSAsExpression: check, TSTypeAssertion: check };
      },
    },
    'no-empty-catch': {
      create(context) {
        return {
          CatchClause(node) {
            if (node.body.body.length === 0) context.report({ node, message: 'Handle the caught error.' });
          },
        };
      },
    },
    'no-object-stringification': {
      create(context) {
        function check(node) {
          const info = classify(node.test);
          const branch = info ? node[info.branch] : null;
          if (!branch) return;
          for (const call of stringCalls(branch)) {
            if (references(call.arguments[0], info.names)) {
              context.report({
                node: call,
                message: 'String() on an object or function is "[object Object]" or source text. Leave that branch empty, or reject the value, and convert only strings and numbers.',
              });
            }
          }
        }
        return { ConditionalExpression: check, IfStatement: check };
      },
    },
    'no-lint-exemption': {
      create(context) {
        return {
          Program() {
            for (const comment of context.sourceCode.getAllComments()) {
              if (/^\s*(?:(?:eslint|oxlint)(?:\b|-(?:disable|enable)\b)|@ts-(?:ignore|expect-error)\b)/u.test(comment.value)) {
                context.report({ loc: comment.loc, message: 'Fix the lint finding in the source.' });
              }
            }
          },
        };
      },
    },
  },
};
