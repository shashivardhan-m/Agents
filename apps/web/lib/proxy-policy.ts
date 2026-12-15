const UUID_RE = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}';
const TRACE_ID_RE = '[A-Za-z0-9_-]{1,128}';

export const MAX_PROXY_BODY_BYTES = 1_048_576; // 1 MiB limit for management JSON payloads
export const UPSTREAM_TIMEOUT_MS = 15_000;

export interface ProxyPolicyRule {
  name: string;
  pattern: RegExp;
  methods: readonly string[];
  appendTrailingSlash?: boolean;
}

const ALLOWLIST_RULES: readonly ProxyPolicyRule[] = [
  {
    name: 'organizations-collection',
    pattern: /^v1\/organizations$/,
    methods: ['GET', 'POST'],
    appendTrailingSlash: true,
  },
  {
    name: 'organization-detail',
    pattern: new RegExp(`^v1/organizations/${UUID_RE}$`, 'i'),
    methods: ['GET', 'PATCH'],
  },
  {
    name: 'organization-projects',
    pattern: new RegExp(`^v1/organizations/${UUID_RE}/projects$`, 'i'),
    methods: ['GET', 'POST'],
  },
  {
    name: 'organization-audit-logs',
    pattern: new RegExp(`^v1/organizations/${UUID_RE}/audit-logs$`, 'i'),
    methods: ['GET'],
  },
  {
    name: 'project-detail',
    pattern: new RegExp(`^v1/projects/${UUID_RE}$`, 'i'),
    methods: ['GET', 'PATCH'],
  },
  {
    name: 'project-api-keys',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/api-keys$`, 'i'),
    methods: ['GET', 'POST'],
  },
  {
    name: 'project-api-key-revoke',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/api-keys/${UUID_RE}$`, 'i'),
    methods: ['DELETE'],
  },
  {
    name: 'project-api-key-rotate',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/api-keys/${UUID_RE}/rotate$`, 'i'),
    methods: ['POST'],
  },
  {
    name: 'project-operations-retention',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/operations/retention$`, 'i'),
    methods: ['PATCH'],
  },
  {
    name: 'organization-members',
    pattern: new RegExp(`^v1/organizations/${UUID_RE}/members$`, 'i'),
    methods: ['GET', 'POST'],
  },
  {
    name: 'organization-member-detail',
    pattern: new RegExp(`^v1/organizations/${UUID_RE}/members/${UUID_RE}$`, 'i'),
    methods: ['PATCH', 'DELETE'],
  },
  {
    name: 'project-traces',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/traces$`, 'i'),
    methods: ['GET'],
  },
  {
    name: 'project-trace-detail',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/traces/${TRACE_ID_RE}$`, 'i'),
    methods: ['GET'],
  },
  {
    name: 'project-trace-finalize',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/traces/${TRACE_ID_RE}/finalize$`, 'i'),
    methods: ['POST'],
  },
  {
    name: 'project-analytics',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/analytics$`, 'i'),
    methods: ['GET'],
  },
  {
    name: 'project-analytics-volume',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/analytics/volume$`, 'i'),
    methods: ['GET'],
  },
  {
    name: 'project-jobs',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/jobs$`, 'i'),
    methods: ['GET'],
  },
  {
    name: 'project-job-detail',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/jobs/${UUID_RE}$`, 'i'),
    methods: ['GET'],
  },
  {
    name: 'project-job-replay',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/jobs/${UUID_RE}/replay$`, 'i'),
    methods: ['POST'],
  },
  {
    name: 'project-operations-status',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/operations/status$`, 'i'),
    methods: ['GET'],
  },
  // Phase 2: Evaluations
  {
    name: 'project-evaluations-evaluators',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/evaluations/evaluators$`, 'i'),
    methods: ['GET'],
  },
  {
    name: 'project-evaluations-preview',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/evaluations/preview$`, 'i'),
    methods: ['POST'],
  },
  {
    name: 'project-evaluations-runs',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/evaluations/runs$`, 'i'),
    methods: ['GET', 'POST'],
  },
  {
    name: 'project-evaluations-run-detail',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/evaluations/runs/${UUID_RE}$`, 'i'),
    methods: ['GET'],
  },
  // Phase 2: Datasets
  {
    name: 'project-datasets',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/datasets$`, 'i'),
    methods: ['GET', 'POST'],
  },
  {
    name: 'project-dataset-detail',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/datasets/${UUID_RE}$`, 'i'),
    methods: ['GET', 'DELETE'],
  },
  {
    name: 'project-dataset-versions',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/datasets/${UUID_RE}/versions$`, 'i'),
    methods: ['GET', 'POST'],
  },
  {
    name: 'project-dataset-version-detail',
    pattern: new RegExp(
      `^v1/projects/${UUID_RE}/datasets/${UUID_RE}/versions/${UUID_RE}$`,
      'i',
    ),
    methods: ['GET'],
  },
  // Phase 2: Experiments & Regressions
  {
    name: 'project-experiments',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/experiments$`, 'i'),
    methods: ['GET', 'POST'],
  },
  {
    name: 'project-experiment-runs',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/experiments/${UUID_RE}/runs$`, 'i'),
    methods: ['GET', 'POST'],
  },
  {
    name: 'project-experiment-run-detail',
    pattern: new RegExp(
      `^v1/projects/${UUID_RE}/experiments/${UUID_RE}/runs/${UUID_RE}$`,
      'i',
    ),
    methods: ['GET'],
  },
  {
    name: 'project-experiment-run-cancel',
    pattern: new RegExp(
      `^v1/projects/${UUID_RE}/experiments/${UUID_RE}/runs/${UUID_RE}/cancel$`,
      'i',
    ),
    methods: ['POST'],
  },
  {
    name: 'project-experiments-regressions',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/experiments/regressions$`, 'i'),
    methods: ['GET'],
  },
  {
    name: 'project-experiments-regressions-compare',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/experiments/regressions/compare$`, 'i'),
    methods: ['POST'],
  },
  // Phase 2: Prompts
  {
    name: 'project-prompts',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/prompts$`, 'i'),
    methods: ['GET', 'POST'],
  },
  {
    name: 'project-prompt-versions',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/prompts/${UUID_RE}/versions$`, 'i'),
    methods: ['GET', 'POST'],
  },
  {
    name: 'project-prompt-version-activate',
    pattern: new RegExp(
      `^v1/projects/${UUID_RE}/prompts/${UUID_RE}/versions/${UUID_RE}/activate$`,
      'i',
    ),
    methods: ['POST'],
  },
  {
    name: 'project-prompt-version-render',
    pattern: new RegExp(
      `^v1/projects/${UUID_RE}/prompts/${UUID_RE}/versions/${UUID_RE}/render$`,
      'i',
    ),
    methods: ['POST'],
  },
  // Phase 2: Guardrails
  {
    name: 'project-guardrails-rules',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/guardrails/rules$`, 'i'),
    methods: ['GET', 'POST'],
  },
  {
    name: 'project-guardrails-rule-detail',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/guardrails/rules/${UUID_RE}$`, 'i'),
    methods: ['PATCH', 'DELETE'],
  },
  {
    name: 'project-guardrails-scan',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/guardrails/scan$`, 'i'),
    methods: ['POST'],
  },
  {
    name: 'project-guardrails-decisions',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/guardrails/decisions$`, 'i'),
    methods: ['GET'],
  },
  // Phase 2: Alerts
  {
    name: 'project-alerts-rules',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/alerts/rules$`, 'i'),
    methods: ['GET', 'POST'],
  },
  {
    name: 'project-alerts-rule-detail',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/alerts/rules/${UUID_RE}$`, 'i'),
    methods: ['PATCH', 'DELETE'],
  },
  {
    name: 'project-alerts-evaluate',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/alerts/evaluate$`, 'i'),
    methods: ['POST'],
  },
  {
    name: 'project-alerts-incidents',
    pattern: new RegExp(`^v1/projects/${UUID_RE}/alerts/incidents$`, 'i'),
    methods: ['GET'],
  },
  {
    name: 'project-alerts-incident-acknowledge',
    pattern: new RegExp(
      `^v1/projects/${UUID_RE}/alerts/incidents/${UUID_RE}/acknowledge$`,
      'i',
    ),
    methods: ['POST'],
  },
  {
    name: 'project-alerts-incident-resolve',
    pattern: new RegExp(
      `^v1/projects/${UUID_RE}/alerts/incidents/${UUID_RE}/resolve$`,
      'i',
    ),
    methods: ['POST'],
  },
];

export type ProxyValidationResult =
  | { allowed: true; normalizedPath: string; ruleName: string }
  | { allowed: false; status: 400 | 403 | 405; reason: string };

const SAFE_SEGMENT_RE = /^[A-Za-z0-9._:-]+$/;

export function validateProxyRequest(
  rawSegments: string[],
  rawMethod: string,
  rawPathname?: string,
): ProxyValidationResult {
  const method = rawMethod.toUpperCase();

  if (rawPathname) {
    const lowerPath = rawPathname.toLowerCase();
    if (
      lowerPath.includes('%2e') ||
      lowerPath.includes('%2f') ||
      lowerPath.includes('%5c') ||
      lowerPath.includes('\\') ||
      lowerPath.includes('//') ||
      /[\x00-\x1f\x7f]/.test(rawPathname)
    ) {
      return { allowed: false, status: 400, reason: 'Malformed proxy path' };
    }
  }

  if (!Array.isArray(rawSegments) || rawSegments.length < 2) {
    return { allowed: false, status: 403, reason: 'Forbidden proxy path' };
  }

  const normalizedSegments: string[] = [];
  for (const segment of rawSegments) {
    if (!segment) continue; // ignore trailing slash artifact if any
    let decoded = segment;
    try {
      decoded = decodeURIComponent(segment);
    } catch {
      return { allowed: false, status: 400, reason: 'Malformed proxy segment encoding' };
    }
    if (
      segment === '.' ||
      segment === '..' ||
      decoded === '.' ||
      decoded === '..' ||
      decoded.includes('/') ||
      decoded.includes('\\') ||
      decoded.includes('?') ||
      decoded.includes('#') ||
      decoded.includes('@') ||
      decoded.includes('%') ||
      /[\x00-\x1f\x7f]/.test(decoded) ||
      !SAFE_SEGMENT_RE.test(decoded)
    ) {
      return { allowed: false, status: 400, reason: 'Invalid proxy path segment' };
    }
    normalizedSegments.push(decoded);
  }

  if (normalizedSegments.length < 2 || normalizedSegments[0] !== 'v1') {
    return { allowed: false, status: 403, reason: 'Forbidden proxy path' };
  }

  const candidatePath = normalizedSegments.join('/');

  for (const rule of ALLOWLIST_RULES) {
    if (rule.pattern.test(candidatePath)) {
      if (!rule.methods.includes(method)) {
        return {
          allowed: false,
          status: 405,
          reason: `Method ${method} is not allowed on this route`,
        };
      }
      return {
        allowed: true,
        normalizedPath: rule.appendTrailingSlash ? `${candidatePath}/` : candidatePath,
        ruleName: rule.name,
      };
    }
  }

  return { allowed: false, status: 403, reason: 'Route is not permitted via BFF proxy' };
}
