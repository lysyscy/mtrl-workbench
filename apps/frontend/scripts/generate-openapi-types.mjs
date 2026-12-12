import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const frontendDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const defaultInput = path.join(frontendDir, 'openapi.json');
const defaultOutput = path.join(frontendDir, 'src/shared/api/generated/contracts.types.ts');

/**
 * 渐进契约白名单：仅生成已覆盖模块的 OpenAPI 200 响应类型，严禁生成 SDK 客户端。
 */
export const WHITELIST_OPERATIONS = [
  'GET /api/m03/notice-list',
  'GET /api/m03/payment-preview',
  'POST /api/m03/actions/category',
  'POST /api/m03/actions/amount',
  'POST /api/m03/actions/stat',
  'POST /api/m03/actions/batch-pay',
  'GET /api/m11/list',
  'GET /api/m11/detail',
  'GET /api/m06/mech-screen',
  'POST /api/m06/material',
  'POST /api/m06/mech-cell',
  'GET /api/m13/ledger',
  'GET /api/m13/ledger/openings',
  'GET /api/m13/reconciliation',
];

function refName(ref) {
  const prefix = '#/components/schemas/';
  if (!ref.startsWith(prefix)) {
    throw new Error(`Unsupported $ref: ${ref}`);
  }
  return ref.slice(prefix.length);
}

function collectRefs(node, visited, allSchemas) {
  if (!node || typeof node !== 'object') return;
  if (typeof node.$ref === 'string') {
    const name = refName(node.$ref);
    if (!visited.has(name)) {
      visited.add(name);
      const target = allSchemas[name];
      if (!target) throw new Error(`Missing schema definition: ${name}`);
      collectRefs(target, visited, allSchemas);
    }
    return;
  }
  for (const val of Object.values(node)) {
    if (Array.isArray(val)) {
      for (const item of val) collectRefs(item, visited, allSchemas);
    } else if (val && typeof val === 'object') {
      collectRefs(val, visited, allSchemas);
    }
  }
}

function renderType(schema) {
  if (!schema || typeof schema !== 'object') return 'unknown';
  if (typeof schema.$ref === 'string') return refName(schema.$ref);
  if (schema.type === 'string' && schema.format === 'decimal-money') return 'MoneyStr';
  if (Array.isArray(schema.enum)) {
    return schema.enum.map(item => JSON.stringify(item)).join(' | ');
  }
  if ('const' in schema) return JSON.stringify(schema.const);
  if (Array.isArray(schema.anyOf)) {
    const parts = schema.anyOf.map(part => renderType(part));
    return [...new Set(parts)].join(' | ');
  }
  if (Array.isArray(schema.oneOf)) {
    const parts = schema.oneOf.map(part => renderType(part));
    return [...new Set(parts)].join(' | ');
  }
  if (schema.type === 'null') return 'null';
  if (schema.type === 'boolean') return 'boolean';
  if (schema.type === 'integer' || schema.type === 'number') return 'number';
  if (schema.type === 'string') return 'string';
  if (schema.type === 'array') {
    const itemType = renderType(schema.items);
    const wrapped = itemType.includes(' | ') ? `(${itemType})` : itemType;
    return `${wrapped}[]`;
  }
  if (schema.type === 'object') {
    if (schema.properties && typeof schema.properties === 'object') {
      const required = new Set(Array.isArray(schema.required) ? schema.required : []);
      const entries = Object.keys(schema.properties)
        .sort()
        .map(key => {
          const opt = required.has(key) ? '' : '?';
          return `${JSON.stringify(key)}${opt}: ${renderType(schema.properties[key])}`;
        });
      if (schema.additionalProperties === true) {
        entries.push('[key: string]: unknown');
      }
      return `{ ${entries.join('; ')} }`;
    }
    if (schema.additionalProperties && typeof schema.additionalProperties === 'object') {
      return `Record<string, ${renderType(schema.additionalProperties)}>`;
    }
    return 'Record<string, unknown>';
  }
  return 'unknown';
}

function renderPropType(propSchema, isRequired) {
  const base = renderType(propSchema);
  if (isRequired || base.split(' | ').includes('undefined')) return base;
  return `${base} | undefined`;
}

function renderInterface(name, schema) {
  if (schema.type !== 'object' || !schema.properties) {
    return `export type ${name} = ${renderType(schema)};`;
  }
  const required = new Set(Array.isArray(schema.required) ? schema.required : []);
  const lines = [`export interface ${name} {`];
  for (const propName of Object.keys(schema.properties).sort()) {
    const propSchema = schema.properties[propName];
    const isRequired = required.has(propName);
    const opt = isRequired ? '' : '?';
    const key = /^[A-Za-z_$][A-Za-z0-9_$]*$/.test(propName) ? propName : JSON.stringify(propName);
    lines.push(`  ${key}${opt}: ${renderPropType(propSchema, isRequired)};`);
  }
  if (schema.additionalProperties === true) {
    lines.push('  [key: string]: unknown;');
  }
  lines.push('}');
  return lines.join('\n');
}

export function generateOpenApiTypes(spec, whitelist = WHITELIST_OPERATIONS) {
  const allSchemas = spec.components?.schemas ?? {};
  const neededSchemas = new Set();
  const contractEntries = [];

  for (const opKey of whitelist) {
    const [methodRaw, routePath] = opKey.split(' ', 2);
    const method = methodRaw.toLowerCase();
    const op = spec.paths?.[routePath]?.[method];
    if (!op) {
      throw new Error(`Whitelisted operation not found in OpenAPI spec: ${opKey}`);
    }
    const respSchema = op.responses?.['200']?.content?.['application/json']?.schema;
    if (!respSchema) {
      throw new Error(`Whitelisted operation missing 200 application/json schema: ${opKey}`);
    }
    collectRefs(respSchema, neededSchemas, allSchemas);
    contractEntries.push([opKey, renderType(respSchema)]);
  }

  const lines = [
    '/** AUTO-GENERATED by scripts/generate-openapi-types.mjs from apps/frontend/openapi.json. */',
    '',
    '/** 2-decimal money string (OpenAPI format: decimal-money, pattern: ^-?\\d+\\.\\d{2}$). */',
    'export type MoneyStr = string;',
    '',
  ];

  for (const schemaName of [...neededSchemas].sort()) {
    lines.push(renderInterface(schemaName, allSchemas[schemaName]));
    lines.push('');
  }

  lines.push('export interface OpenApiResponseContracts {');
  for (const [opKey, tsType] of contractEntries) {
    lines.push(`  ${JSON.stringify(opKey)}: ${tsType};`);
  }
  lines.push('}');
  lines.push('');

  return `${lines.join('\n')}`;
}

function parseCliArgs(argv) {
  let input = defaultInput;
  let output = defaultOutput;
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i] === '--input' && argv[i + 1]) {
      input = path.resolve(argv[i + 1]);
      i += 1;
    } else if (argv[i] === '--output' && argv[i + 1]) {
      output = path.resolve(argv[i + 1]);
      i += 1;
    }
  }
  return { input, output };
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const { input, output } = parseCliArgs(process.argv.slice(2));
  const spec = JSON.parse(fs.readFileSync(input, 'utf8'));
  const content = generateOpenApiTypes(spec);
  fs.mkdirSync(path.dirname(output), { recursive: true });
  fs.writeFileSync(output, content, 'utf8');
  console.log(`Generated ${path.relative(frontendDir, output)} (${WHITELIST_OPERATIONS.length} whitelisted operations)`);
}
