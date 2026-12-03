import { useContext, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowDown, ArrowUp, Plus, RotateCcw, Save, Trash2 } from 'lucide-react'
import { api, token } from './api'
import { Busy, ErrorBox, IconButton, Notice } from './ui'

const operations = { create: 'Crea', edit: 'Modifica', upscale: 'Upscale', img2video: 'Video' } as const
type Operation = keyof typeof operations
type ComfyNode = { id: string; url: string; operations: Operation[] }
type OllamaHost = { id: string; url: string; model: string }
type ConnectionSettings = { comfy_nodes: ComfyNode[]; ollama_hosts: OllamaHost[]; active_ollama: string | null }
type Draft<T> = T & { rowKey: string }
type Catalog = { url: string; models?: string[]; error?: string; loading?: boolean }
const withKey = <T,>(entry: T): Draft<T> => ({ ...entry, rowKey: token() })
const identifier = '[A-Za-z0-9][A-Za-z0-9_\\-]{0,63}'

export function Connections() {
  const query = useQuery({ queryKey: ['connections'], queryFn: () => api<ConnectionSettings>('/settings/connections') })
  if (query.isPending) return <Busy />
  if (!query.data) return <ErrorBox error={query.error} />
  return <ConnectionForm initial={query.data} />
}

function ConnectionForm({ initial }: { initial: ConnectionSettings }) {
  const [nodes, setNodes] = useState(() => initial.comfy_nodes.map(withKey))
  const [hosts, setHosts] = useState(() => initial.ollama_hosts.map(withKey))
  const [active, setActive] = useState(() => hosts.find(host => host.id === initial.active_ollama)?.rowKey || '')
  const [password, setPassword] = useState('')
  const [catalogs, setCatalogs] = useState<Record<string, Catalog>>({})
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const cache = useQueryClient()
  const notice = useContext(Notice)

  function moveNode(index: number, direction: number) {
    setNodes(current => {
      const next = [...current]
      const target = index + direction
      if (target >= 0 && target < next.length) [next[index], next[target]] = [next[target], next[index]]
      return next
    })
  }
  function editNode(rowKey: string, patch: Partial<ComfyNode>) {
    setNodes(current => current.map(node => node.rowKey === rowKey ? { ...node, ...patch } : node))
  }
  function editHost(rowKey: string, patch: Partial<OllamaHost>) {
    setHosts(current => current.map(host => host.rowKey === rowKey ? { ...host, ...patch } : host))
  }
  function addHost() {
    const host = withKey({ id: '', url: '', model: '' })
    setHosts(current => [...current, host])
    if (!hosts.length) setActive(host.rowKey)
  }
  async function loadModels(host: Draft<OllamaHost>) {
    const url = host.url.trim()
    setCatalogs(current => ({ ...current, [host.rowKey]: { url, loading: true } }))
    try {
      const { models } = await api<{ models: string[] }>('/settings/ollama/models', 'POST', { password, url })
      setCatalogs(current => current[host.rowKey]?.url === url ? { ...current, [host.rowKey]: { url, models } } : current)
      setHosts(current => current.map(item => item.rowKey === host.rowKey && item.url.trim() === url && !models.includes(item.model)
        ? { ...item, model: '' } : item))
    } catch (reason) {
      setCatalogs(current => current[host.rowKey]?.url === url ? { ...current, [host.rowKey]: { url, error: (reason as Error).message } } : current)
    }
  }
  return <form className="form-stack" onSubmit={async event => {
    event.preventDefault()
    if (saving || hosts.some(host => catalogs[host.rowKey]?.loading)) return
    setSaving(true); setError('')
    try {
      const saved = await api<ConnectionSettings>('/settings/connections', 'PUT', {
        password,
        comfy_nodes: nodes.map(({ id, url, operations }) => ({ id, url, operations })),
        ollama_hosts: hosts.map(({ id, url, model }) => ({ id, url, model })),
        active_ollama: hosts.find(host => host.rowKey === active)?.id ?? null,
      })
      cache.setQueryData(['connections'], saved)
      setNodes(current => saved.comfy_nodes.map((node, index) => ({ ...node, rowKey: current[index].rowKey })))
      setHosts(current => saved.ollama_hosts.map((host, index) => ({ ...host, rowKey: current[index].rowKey })))
      setPassword('')
      for (const key of ['session', 'loras', 'comfy-nodes']) void cache.invalidateQueries({ queryKey: [key] })
      notice('Connessioni salvate')
    } catch (reason) { setError((reason as Error).message) }
    finally { setSaving(false) }
  }}>
    <fieldset className="composer-fields" disabled={saving}>
      <div className="section-toolbar"><h3>ComfyUI</h3><button type="button" className="secondary" disabled={nodes.length >= 32} onClick={() => setNodes(current => [...current, withKey({ id: '', url: '', operations: ['create', 'edit'] })])}><Plus size={17} />Aggiungi nodo</button></div>
      {nodes.map((node, index) => <fieldset className="prompt-picker" key={node.rowKey}>
        <legend>Priorità {index + 1}</legend>
        <div className="two-columns">
          <label>Nome nodo<input value={node.id} pattern={identifier} maxLength={64} required onChange={event => editNode(node.rowKey, { id: event.target.value })} /></label>
          <label>URL ComfyUI<input type="url" value={node.url} placeholder="http://gpu.lan:8188" maxLength={2048} required onChange={event => editNode(node.rowKey, { url: event.target.value })} /></label>
        </div>
        <div className="result-actions">{(Object.keys(operations) as Operation[]).map(operation => <label className="check-label" key={operation}>
          <input type="checkbox" checked={node.operations.includes(operation)} disabled={node.operations.length === 1 && node.operations.includes(operation)} onChange={event => editNode(node.rowKey, { operations: event.target.checked ? [...node.operations, operation] : node.operations.filter(value => value !== operation) })} />{operations[operation]}
        </label>)}</div>
        <div className="result-actions">
          <IconButton label={`Alza priorità nodo ${index + 1}`} disabled={index === 0} onClick={() => moveNode(index, -1)}><ArrowUp size={17} /></IconButton>
          <IconButton label={`Abbassa priorità nodo ${index + 1}`} disabled={index === nodes.length - 1} onClick={() => moveNode(index, 1)}><ArrowDown size={17} /></IconButton>
          <IconButton label={`Rimuovi nodo ${index + 1}`} disabled={nodes.length === 1} onClick={() => setNodes(current => current.filter(item => item.rowKey !== node.rowKey))}><Trash2 size={17} /></IconButton>
        </div>
      </fieldset>)}
      <div className="section-toolbar"><h3>Ollama</h3><button type="button" className="secondary" disabled={hosts.length >= 32} onClick={addHost}><Plus size={17} />Aggiungi host</button></div>
      <label>Host dell’assistente<select value={active} onChange={event => setActive(event.target.value)}><option value="">Disattivato</option>{hosts.map((host, index) => <option value={host.rowKey} key={host.rowKey}>{host.id || `Host ${index + 1}`}</option>)}</select></label>
      <label>Password amministratore<input type="password" autoComplete="current-password" value={password} maxLength={1024} onChange={event => setPassword(event.target.value)} required /></label>
      {hosts.map((host, index) => {
        const catalog = catalogs[host.rowKey]?.url === host.url.trim() ? catalogs[host.rowKey] : undefined
        const models = catalog?.models ?? (host.model ? [host.model] : [])
        return <fieldset className="prompt-picker" key={host.rowKey}>
          <legend>Ollama {index + 1}</legend>
          <div className="two-columns">
            <label>Nome host<input value={host.id} pattern={identifier} maxLength={64} required onChange={event => editHost(host.rowKey, { id: event.target.value })} /></label>
            <label>URL Ollama<input type="url" value={host.url} placeholder="http://llm.lan:11434" maxLength={2048} required onChange={event => editHost(host.rowKey, { url: event.target.value, model: '' })} /></label>
          </div>
          <label>Modello<select value={host.model} required onChange={event => editHost(host.rowKey, { model: event.target.value })}>
            <option value="">{catalog?.models?.length === 0 ? 'Nessun modello installato' : models.length ? 'Scegli un modello' : 'Carica i modelli'}</option>
            {models.map(model => <option key={model} value={model}>{model}</option>)}
          </select></label>
          <div className="result-actions">
            <button type="button" className="secondary" disabled={!host.url.trim() || !password || catalogs[host.rowKey]?.loading} onClick={() => void loadModels(host)}><RotateCcw size={17} />{catalog?.loading ? 'Caricamento...' : 'Carica modelli'}</button>
            <IconButton label={`Rimuovi host Ollama ${index + 1}`} onClick={() => { setHosts(current => current.filter(item => item.rowKey !== host.rowKey)); if (active === host.rowKey) setActive('') }}><Trash2 size={17} /></IconButton>
          </div>
          <ErrorBox error={catalog?.error} />
        </fieldset>
      })}
      <ErrorBox error={error} />
      <button className="primary" disabled={saving || !password || hosts.some(host => catalogs[host.rowKey]?.loading)}><Save size={18} />{saving ? 'Salvataggio...' : 'Salva connessioni'}</button>
    </fieldset>
  </form>
}