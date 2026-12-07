import { useContext, useState } from 'react'
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { ArrowLeft, ArrowUpRight, Eye, EyeOff, Pencil, ScanFace, Tags, UserRoundPlus } from 'lucide-react'
import { api, queryString } from './api'
import type { Page, Person, Tag } from './api'
import { AssetGrid } from './Gallery'
import { FaceAssignment, FacePreview } from './FaceAssignment'
import { Busy, Empty, ErrorBox, IconButton, Notice, PersonNameDialog } from './ui'

type UnassignedFace = { id: string; asset_id: string; name: string }

function UnassignedFaces({ people }: { people: Person[] }) {
  const [active, setActive] = useState<UnassignedFace | null>(null)
  const [hidden, setHidden] = useState(false)
  const cache = useQueryClient()
  const notice = useContext(Notice)
  const query = useInfiniteQuery({ queryKey: ['unassigned-faces', hidden], initialPageParam: 0,
    queryFn: ({ pageParam }) => api<Page<UnassignedFace>>(`/faces/unassigned?${queryString({ offset: pageParam, hidden })}`),
    getNextPageParam: page => page.next ?? undefined })
  const visibility = useMutation({
    mutationFn: ({ id, hide }: { id: string; hide: boolean }) => api(`/faces/${id}`, 'PATCH', { hidden: hide }),
    onSuccess: async (_result, { hide }) => {
      await Promise.all([cache.invalidateQueries({ queryKey: ['unassigned-faces'] }), cache.invalidateQueries({ queryKey: ['assets'] })])
      notice(hide ? 'Volto nascosto' : 'Volto riportato tra i non assegnati')
    },
  })
  const faces = query.data?.pages.flatMap(page => page.items) || []
  return <>
    <div className="section-toolbar"><h2>{hidden ? 'Volti nascosti' : 'Volti non assegnati'}</h2>
      <button type="button" className="secondary" aria-pressed={hidden} onClick={() => { visibility.reset(); setHidden(!hidden) }} disabled={visibility.isPending}><EyeOff size={17} />Nascosti</button>
    </div>
    <ErrorBox error={query.error} />
    <ErrorBox error={visibility.error} />
    {query.isPending ? <Busy /> : faces.length ? <div className="collection-grid">{faces.map(face => <div className="collection-tile" key={face.id}>
      {hidden ? <FacePreview thumb={`/api/faces/${face.id}/thumb`} /> : <button type="button" className="face-tile-button" aria-label={`Assegna volto in ${face.name}`} onClick={() => setActive(face)}><FacePreview thumb={`/api/faces/${face.id}/thumb`} /></button>}
      <div className="face-tile-actions">
      {!hidden && <button type="button" className="secondary" onClick={() => setActive(face)}><UserRoundPlus size={16} />Assegna</button>}
      <IconButton label={hidden ? 'Mostra di nuovo' : 'Nascondi volto'} disabled={visibility.isPending} onClick={() => visibility.mutate({ id: face.id, hide: !hidden })}>{hidden ? <Eye size={17} /> : <EyeOff size={17} />}</IconButton>
      <Link className="icon-button" to={`/assets/${face.asset_id}`} title={face.name} aria-label={`Apri ${face.name}`}><ArrowUpRight size={17} /></Link></div>
    </div>)}</div> : !query.error && <Empty title={hidden ? 'Nessun volto nascosto' : 'Nessun volto da assegnare'} />}
    {query.hasNextPage && <button type="button" className="secondary collection-more" disabled={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>{query.isFetchingNextPage ? 'Caricamento...' : 'Carica altri volti'}</button>}
    {active && <FaceAssignment key={active.id} faceId={active.id} assetId={active.asset_id} people={people} close={() => setActive(null)} />}
  </>
}

export function Explore() {
  const [params, setParams] = useSearchParams()
  const cache = useQueryClient()
  const notice = useContext(Notice)
  const [renaming, setRenaming] = useState(false)
  const [renameTarget, setRenameTarget] = useState<Person | null>(null)
  const people = useQuery({ queryKey: ['people'], queryFn: () => api<Person[]>('/people'), refetchInterval: 10000 })
  const tags = useQuery({ queryKey: ['tags', 'assigned'], queryFn: () => api<Tag[]>('/tags?assigned_only=true'), refetchInterval: 10000 })
  const mode = params.get('mode') === 'tags' ? 'tags' : 'faces'
  const kind = params.get('kind') || 'all'
  const mediaType = params.get('media_type') || ''
  const person = params.get('person') || 'any'
  const tag = params.get('tag') || 'any'
  const suggested = params.get('suggested') === 'true'
  const selectedPerson = people.data?.find(item => item.id === person)
  const peopleOverview = mode === 'faces' && person === 'any'
  const unassigned = mode === 'faces' && person === 'unassigned'
  const tagsOverview = mode === 'tags' && tag === 'any'
  const selectedTag = tags.data?.find(item => item.id === tag)
  async function renamePerson(name: string) {
    if (!renameTarget) return
    setRenaming(true)
    try {
      const result = await api<{ id: string }>(`/people/${renameTarget.id}`, 'PATCH', { name })
      filter('person', result.id)
      await cache.invalidateQueries({ queryKey: ['people'] })
      await cache.invalidateQueries({ queryKey: ['assets'] })
      notice('Persona rinominata')
    }
    finally { setRenaming(false) }
  }
  function filter(key: string, value: string) {
    const next = new URLSearchParams(params)
    next.set(key, value)
    setParams(next, { replace: true })
  }
  function collectionLink(key: string, value?: string) {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value)
    else next.delete(key)
    return `?${next}`
  }
  const filters = {
    kind,
    media_type: mediaType || undefined,
    person_id: mode === 'faces' ? person : undefined,
    tag_id: mode === 'tags' ? tag : undefined,
    include_suggested: mode === 'tags' && suggested,
  }
  return <>
    <div className="page-heading gallery-heading"><h1>Volti e tag</h1></div>
    <div className="explore-controls">
      <div className="explore-modes" role="group" aria-label="Esplora per">
        <button type="button" aria-pressed={mode === 'faces'} onClick={() => filter('mode', 'faces')}><ScanFace size={18} />Volti</button>
        <button type="button" aria-pressed={mode === 'tags'} onClick={() => filter('mode', 'tags')}><Tags size={18} />Tag</button>
      </div>
      {mode === 'faces' && !peopleOverview && <Link className="secondary" to={collectionLink('person')}><ArrowLeft size={17} />Tutti i volti</Link>}
      {mode === 'tags' && !tagsOverview && <Link className="secondary" to={collectionLink('tag')}><ArrowLeft size={17} />Tutti i tag</Link>}
      {mode === 'faces' && selectedPerson && <IconButton label="Rinomina persona" disabled={renaming} onClick={() => setRenameTarget(selectedPerson)}><Pencil size={18} /></IconButton>}
      {!peopleOverview && !tagsOverview && !unassigned && <><label>Origine<select value={kind} onChange={event => filter('kind', event.target.value)}><option value="all">Tutte</option><option value="original">Originali</option><option value="edit">Elaborazioni</option></select></label>
      <label>Formato<select value={mediaType} onChange={event => filter('media_type', event.target.value)}><option value="">Foto e video</option><option value="image">Foto</option><option value="video">Video</option></select></label></>}
      {mode === 'tags' && !tagsOverview && <label className="check-label"><input type="checkbox" checked={suggested} onChange={event => filter('suggested', String(event.target.checked))} />Includi suggeriti</label>}
    </div>
    <ErrorBox error={mode === 'faces' ? people.error : tags.error} />
    {peopleOverview ? <>
      <div className="section-toolbar"><h2>Persone</h2><Link className="secondary" to={collectionLink('person', 'unassigned')}><ScanFace size={17} />Non assegnati</Link></div>
      {people.isPending ? <Busy /> : people.data?.length ? <div className="collection-grid">{people.data.map(item => <Link className="collection-tile" key={item.id} to={collectionLink('person', item.id)}>
        <FacePreview thumb={item.thumb} />
        <strong>{item.name}</strong><small>{item.count} {item.count === 1 ? 'immagine' : 'immagini'}</small>
      </Link>)}</div> : !people.error && <Empty title="Nessuna persona" />}
    </> : tagsOverview ? <>
      <h2 className="section-heading">Tag</h2>
      {tags.isPending ? <Busy /> : tags.data?.length ? <div className="collection-grid">{tags.data.map(item => <Link className="collection-tile" key={item.id} to={collectionLink('tag', item.id)}>
        <div className="collection-preview"><Tags aria-hidden="true" />{item.thumb && <img key={item.thumb} src={item.thumb} alt="" loading="lazy" onError={event => { event.currentTarget.hidden = true }} />}</div>
        <strong>{item.name}</strong>
      </Link>)}</div> : !tags.error && <Empty title="Nessun tag" />}
    </> : unassigned ? <UnassignedFaces people={people.data || []} /> : <>
      <h2 className="section-heading">{mode === 'tags' ? selectedTag?.name || 'Tag' : selectedPerson?.name || 'Persona'}</h2>
      <AssetGrid key={queryString(filters)} filters={filters} />
    </>}
    {renameTarget && <PersonNameDialog initialName={renameTarget.name} people={people.data || []} save={renamePerson} close={() => setRenameTarget(null)} />}
  </>
}