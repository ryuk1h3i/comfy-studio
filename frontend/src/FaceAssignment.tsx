import { useContext, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Search, UserRound, UserRoundPlus } from 'lucide-react'
import { api } from './api'
import type { Person } from './api'
import { ErrorBox, Modal, Notice } from './ui'

export function FacePreview({ thumb }: { thumb?: string }) {
  return <div className="collection-preview"><UserRound aria-hidden="true" />{thumb && <img key={thumb} src={thumb} alt="" loading="lazy" onError={event => { event.currentTarget.hidden = true }} />}</div>
}

export function FaceAssignment({ faceId, assetId, personId, people, close }: { faceId: string; assetId: string; personId?: string | null; people: Person[]; close: () => void }) {
  const cache = useQueryClient()
  const notice = useContext(Notice)
  const [mode, setMode] = useState(people.length ? 'existing' : 'new')
  const [search, setSearch] = useState('')
  const [name, setName] = useState('')
  const [selected, setSelected] = useState(personId || '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const matched = people.filter(person => person.name.toLocaleLowerCase('it').includes(search.trim().toLocaleLowerCase('it')))

  async function save(payload: { person_id: string | null } | { new_person: string }) {
    setBusy(true)
    setError('')
    try {
      await api(`/faces/${faceId}`, 'PATCH', payload)
      await Promise.all([['asset', assetId], ['assets'], ['people'], ['unassigned-faces']].map(queryKey => cache.invalidateQueries({ queryKey })))
      notice('Assegnazione aggiornata')
      close()
    } catch (reason) {
      setError((reason as Error).message)
    } finally { setBusy(false) }
  }

  return <Modal title="Assegna volto" close={close}><form className="form-stack" onSubmit={event => {
    event.preventDefault()
    if (!busy && mode === 'new' && name.trim()) void save({ new_person: name.trim() })
    if (!busy && mode === 'existing' && selected) void save({ person_id: selected })
  }}>
    <div className="assignment-source"><FacePreview thumb={`/api/faces/${faceId}/thumb`} /></div>
    <div className="explore-modes" role="group" aria-label="Tipo di assegnazione">
      <button type="button" aria-pressed={mode === 'existing'} onClick={() => setMode('existing')}><UserRound size={17} />Persona esistente</button>
      <button type="button" aria-pressed={mode === 'new'} onClick={() => setMode('new')}><UserRoundPlus size={17} />Nuova persona</button>
    </div>
    {mode === 'existing' ? <>
      <label className="search"><Search size={17} /><input type="search" aria-label="Cerca persona" placeholder="Cerca persona" value={search} onChange={event => setSearch(event.target.value)} /></label>
      <fieldset className="assignment-options" aria-label="Persone">{matched.map(person => <label className="assignment-option" key={person.id}>
        <input type="radio" name="person" value={person.id} checked={selected === person.id} onChange={() => setSelected(person.id)} />
        <FacePreview thumb={person.thumb} /><span>{person.name}</span>
      </label>)}{!matched.length && <p role="status">Nessuna persona trovata</p>}</fieldset>
    </> : <label>Nome<input required maxLength={100} value={name} onChange={event => setName(event.target.value)} /></label>}
    <ErrorBox error={error} />
    <div className="result-actions"><button className="primary" disabled={busy || !(mode === 'new' ? name.trim() : selected)}>{busy ? 'Salvataggio...' : mode === 'new' ? 'Crea e assegna' : 'Assegna'}</button>
      {personId && <button type="button" className="secondary" disabled={busy} onClick={() => void save({ person_id: null })}>Rimuovi assegnazione</button>}</div>
  </form></Modal>
}