/**
 * Sub-Store Script Operator for serving client-specific backmoon profiles
 * from a single managed `profiles.json` file resource.
 *
 * Public template: fill CONFIG below only inside your private Sub-Store instance
 * (or pass arguments via Sub-Store Script Operator args / query params).
 *
 * Supported `?client=` (or `?target=`) values:
 *   - mihomo  (aliases: nuc, ubuntu, clashmeta, clash)
 *   - openclash (alias: openwrt)
 *   - flclash (aliases: windows, desktop)
 *   - android (aliases: flclash_android, flclash-android)
 *   - stash
 *   - loon
 *
 * When no explicit query parameter is passed, the User-Agent header is used.
 */
const CONFIG = {
  baseUrl: '',
  collection: 'AllNodes',
  providerName: 'AllNodes',
  providerPath: './providers/allnodes.yaml',
  secrets: {
    mihomo: 'replace-with-strong-secret',
    openclash: 'replace-with-strong-secret',
    flclash: 'replace-with-strong-secret',
    android: 'replace-with-strong-secret',
    stash: 'replace-with-strong-secret',
  },
};

const ALIASES = {
  mihomo: 'mihomo',
  nuc: 'mihomo',
  ubuntu: 'mihomo',
  clashmeta: 'mihomo',
  clash: 'mihomo',
  openclash: 'openclash',
  openwrt: 'openclash',
  flclash: 'flclash',
  windows: 'flclash',
  desktop: 'flclash',
  android: 'android',
  flclash_android: 'android',
  'flclash-android': 'android',
  stash: 'stash',
  loon: 'loon',
};

function resolveClient(query, headers, options) {
  const rawParam =
    (query && (query.client || query.target)) ||
    (options && (options.client || options.target)) ||
    '';
  const normalized = String(rawParam).trim().toLowerCase();
  if (normalized && ALIASES[normalized]) {
    return ALIASES[normalized];
  }

  const ua = String(
    (headers && (headers['user-agent'] || headers['User-Agent'])) || '',
  );
  if (/stash/i.test(ua)) return 'stash';
  if (/loon/i.test(ua)) return 'loon';
  if (/openclash/i.test(ua)) return 'openclash';
  if (/flclash/i.test(ua) && /android/i.test(ua)) return 'android';
  if (/flclash/i.test(ua)) return 'flclash';
  return 'mihomo';
}

function getArg(name, fallback) {
  if (typeof $arguments === 'object' && $arguments && $arguments[name] != null && $arguments[name] !== '') {
    return $arguments[name];
  }
  return fallback;
}

function operator(input) {
  const rawContent = input && typeof input.$content === 'string' ? input.$content : '';
  const profiles = JSON.parse(rawContent);

  const options = (input && input.$options) || {};
  const req = options._req || {};
  const client = resolveClient(req.query, req.headers, options);

  const template = profiles[client];
  if (!template) {
    throw new Error(`Unknown profile target: ${client}`);
  }

  const baseUrl = String(getArg('baseUrl', CONFIG.baseUrl)).replace(/\/+$/, '');
  const collection = String(getArg('collection', CONFIG.collection));
  const providerName = String(getArg('providerName', CONFIG.providerName));
  const providerPath = String(getArg('providerPath', CONFIG.providerPath));
  const secrets = (CONFIG && CONFIG.secrets) || {};
  const secret = String(getArg('secret', secrets[client] || 'replace-with-strong-secret'));

  let rendered;
  if (client === 'loon') {
    const remoteLine = `${providerName} = ${baseUrl}/download/collection/${collection},udp=default,fast-open=default,vmess-aead=true,skip-cert-verify=default,enabled=true`;
    rendered = template.replace(/__LOON_REMOTE_PROXY__/g, remoteLine);
  } else {
    const targetParam = client === 'stash' ? 'Stash' : 'ClashMeta';
    const subUrl = `${baseUrl}/download/collection/${collection}?target=${targetParam}`;
    rendered = template
      .replace(/__PROVIDER_NAME__/g, providerName)
      .replace(/__PROVIDER_PATH__/g, providerPath)
      .replace(/__SUB_URL__/g, subUrl)
      .replace(/__SECRET__/g, secret);
  }

  const prevRes = options._res || {};
  const prevHeaders = prevRes.headers || {};
  options._res = {
    ...prevRes,
    headers: {
      ...prevHeaders,
      'X-Backmoon-Client': client,
    },
  };

  return {
    ...input,
    $options: options,
    $content: rendered,
  };
}
