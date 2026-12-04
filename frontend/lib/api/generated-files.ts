import { fromMarkdown } from 'mdast-util-from-markdown';
import { toString as nodeText } from 'mdast-util-to-string';
import { filenameFromUrl, isProtectedDownloadUrl } from './authenticated-download';
import { toApiPath } from './first-party';
import { apiFetch, type ApiFetchOptions } from './transport';

export interface GeneratedFile {
  id: string;
  name: string;
  format: string;
  source: 'export' | 'report' | 'delivery' | 'chat' | 'georef' | 'brief'
    | 'atlas' | 'temporal' | 'batch';
  created_at: number | null;
  download_url: string | null;
  /** GOAL-20261130-02 additive：生命周期投影（旧服务端可能缺席 → null）。 */
  status: 'ready' | 'pending' | 'verifying' | 'failed' | 'cancelled'
    | 'expired' | 'superseded' | 'stale' | 'corrupt' | 'unavailable'
    | 'unknown' | null;
  size_bytes: number | null;
  media_type: string | null;
  progress: number | null;
}

/** GOAL-20261201-04：group 成员（atlas/temporal/batch/delivery 组展开）。 */
export interface GeneratedFileMember {
  id: string;
  name: string;
  role: string;
  size_bytes: number | null;
  sha256: string | null;
  media_type: string | null;
  download_url: string | null;
  status: string | null;
  error_code: string | null;
  alias_of: string | null;
}

export interface GeneratedFileDetail {
  id: string;
  name: string;
  format: string;
  source: string;
  media_type: string | null;
  created_at: number | null;
  download_url: string | null;
  lifecycle: { status: string; progress: number | null; progress_message: string | null; error_code: string | null };
  evidence: { attestation: string; size_bytes: number | null; sha256: string | null };
  capabilities: { download: boolean; range_requests: boolean; native_ticket: boolean; preview: string[] };
  provenance: { kind: string; authority_id: string; revision: number | null; mapspec_revision: number | null };
  members: GeneratedFileMember[];
  versions: string[];
}

/**
 * 稳定 file id 的富投影（组展开/成员/版本/证据）。成员 download_url 同样
 * 过 protected-path 白名单，不把任意 URL 交给原生导航。
 */
export async function getGeneratedFileDetail(
  fileId: string,
  options: Pick<ApiFetchOptions, 'ownerToken' | 'signal'> & { sessionId?: string | null } = {},
): Promise<GeneratedFileDetail> {
  const params = new URLSearchParams({ file_id: fileId });
  if (options.sessionId) params.set('session_id', options.sessionId);
  const detail = await apiFetch<GeneratedFileDetail>(
    `/api/v1/files/detail?${params.toString()}`,
    { ...options, cache: 'no-store' },
  );
  return {
    ...detail,
    download_url: detail.download_url ? downloadPath(detail.download_url) : null,
    members: (detail.members ?? []).map(member => ({
      ...member,
      status: member.status ?? null,
      error_code: member.error_code ?? null,
      alias_of: member.alias_of ?? null,
      download_url: member.download_url ? downloadPath(member.download_url) : null,
    })),
  };
}

/**
 * 结构判定（与后端 batch.is_group_file_id 同构）：组行可展开成员。
 * 成员 id 带第二段（atlas:{job}:pdf / temporal:{job}:animation / batch:{job}:0）。
 */
export function isGroupFile(fileId: string): boolean {
  const colon = fileId.indexOf(':');
  if (colon <= 0) return false;
  const kind = fileId.slice(0, colon);
  const rest = fileId.slice(colon + 1);
  if (!rest) return false;
  if (kind === 'delivery' || kind === 'temporal') return !rest.includes(':');
  if (kind === 'atlas' || kind === 'batch') return /^\d+$/.test(rest);
  return false;
}

interface FileMessage {
  role: string;
  content: string;
  timestamp?: Date | number | null;
}

function downloadPath(url: string): string | null {
  if (!isProtectedDownloadUrl(url)) return null;
  const path = toApiPath(url).split('#')[0];
  return path || null;
}

export async function listGeneratedFiles(
  sessionId: string,
  options: Pick<ApiFetchOptions, 'ownerToken' | 'signal'> = {},
): Promise<GeneratedFile[]> {
  const response = await apiFetch<{ items: GeneratedFile[] }>(
    `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/generated-files`,
    { ...options, cache: 'no-store' },
  );
  return response.items.map((file) => ({
    ...file,
    status: file.status ?? null,
    size_bytes: file.size_bytes ?? null,
    media_type: file.media_type ?? null,
    progress: file.progress ?? null,
    download_url: file.download_url ? downloadPath(file.download_url) : null,
  }));
}

/**
 * GOAL-20261130-02：下载资格 = 声明状态可下载 + URL 在场。pending/
 * failed/cancelled 等条目仍展示（生成中/失败可见），但不可触发下载。
 * status 缺席（旧服务端/消息链接）→ 仅凭 URL 判定（向后兼容）。
 */
export function isDownloadableFile(file: GeneratedFile): boolean {
  if (!file.download_url) return false;
  if (file.status == null) return true;
  return ['ready', 'superseded', 'stale'].includes(file.status);
}

type MarkdownNode = ReturnType<typeof fromMarkdown>['children'][number];
const messageCache = new WeakMap<FileMessage, GeneratedFile[]>();

function fileKey(path: string): string {
  const url = new URL(path, 'https://local.invalid');
  const member = url.pathname.startsWith('/api/v1/data-delivery/jobs/') && url.searchParams.get('member');
  return member ? `${url.pathname}?member=${encodeURIComponent(member)}` : url.pathname;
}

function deliveryMemberKey(jobId: string, name: string): string {
  return `/api/v1/data-delivery/jobs/${encodeURIComponent(jobId)}/download?member=${encodeURIComponent(name)}`;
}

function messageFiles(message: FileMessage): GeneratedFile[] {
  if (message.role !== 'assistant' || !message.content.includes('/api/v1/')) return [];
  const cached = messageCache.get(message);
  if (cached) return cached;

  const tree = fromMarkdown(message.content);
  const definitions = new Map<string, string>();
  const files: GeneratedFile[] = [];
  const stamp = message.timestamp?.valueOf();
  const created = typeof stamp === 'number' && Number.isFinite(stamp) ? stamp / 1000 : null;

  function add(url: string, label: string) {
    const path = downloadPath(url);
    if (!path) return;
    const key = fileKey(path);
    const urlInfo = new URL(key, 'https://local.invalid');
    const filename = urlInfo.searchParams.get('member')?.split('/').pop() || filenameFromUrl(key);
    const title = label && label !== url ? label : urlInfo.pathname.split('/').at(-2);
    const name = filename === 'download' && title ? title : filename;
    const format = name.match(/\.([a-z0-9]{1,10})$/i)?.[1].toLowerCase() || '';
    // 消息链接无权威锚：status=null = "URL 即事实"（可下载、无 chip；
    // 与显式 unknown="有权威但不可判别"语义不同，文档口径见 isDownloadableFile）。
    files.push({
      id: key, name, format, source: 'chat', created_at: created,
      download_url: path, status: null, size_bytes: null,
      media_type: null, progress: null,
    });
  }

  function collectDefinitions(node: MarkdownNode) {
    if (node.type === 'definition' && !definitions.has(node.identifier)) definitions.set(node.identifier, node.url);
    if ('children' in node) node.children.forEach(collectDefinitions);
  }
  function collectLinks(node: MarkdownNode) {
    if (node.type === 'link' || node.type === 'image') {
      add(node.url, nodeText(node));
    } else if (node.type === 'linkReference' || node.type === 'imageReference') {
      const url = definitions.get(node.identifier);
      if (url) add(url, nodeText(node));
    } else if (node.type === 'text') {
      // Some tool replies show the URL as prose. Only match whole URL tokens.
      for (const match of node.value.matchAll(/(?:^|[\s(（])((?:https?:\/\/|\/api\/v1\/)[^\s<>"`）)。，]+)/gi)) {
        add(match[1].replace(/[.,;!?]+$/, ''), '');
      }
    } else if ('children' in node) {
      node.children.forEach(collectLinks);
    }
  }
  tree.children.forEach(collectDefinitions);
  tree.children.forEach(collectLinks);
  messageCache.set(message, files);
  return files;
}

export function filesFromMessages(messages: readonly FileMessage[]): GeneratedFile[] {
  // The newest reply may contain a refreshed signed link for the same file.
  return [...messages].reverse().flatMap(messageFiles);
}

export function generatedFileKey(file: GeneratedFile): string {
  if (file.source === 'delivery') {
    const match = /^delivery:([^:]+):(.+)$/.exec(file.id);
    if (match) return deliveryMemberKey(match[1], match[2]);
  }
  if (file.download_url) return fileKey(file.download_url);
  if (file.source === 'report' && file.id.startsWith('report:')) {
    return `/api/v1/reports/${encodeURIComponent(file.id.slice('report:'.length))}/download`;
  }
  if (file.source === 'export' && file.id.startsWith('ref:export/')) {
    return `/api/v1/export/download/${encodeURIComponent(file.id.slice('ref:export/'.length))}`;
  }
  return file.id;
}

export function mergeGeneratedFiles(catalog: GeneratedFile[], fromChat: GeneratedFile[]): GeneratedFile[] {
  const files = new Map<string, GeneratedFile>();
  const catalogUrls = new Set<string>();
  for (const file of catalog) {
    files.set(generatedFileKey(file), file);
    if (file.download_url) catalogUrls.add(fileKey(file.download_url));
  }
  for (const file of fromChat) {
    const key = generatedFileKey(file);
    if (!files.has(key) && !catalogUrls.has(key)) files.set(key, file);
  }
  return [...files.values()];
}
