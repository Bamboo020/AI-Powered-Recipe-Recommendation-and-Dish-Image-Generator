import React, {useEffect, useRef, useState} from 'react';

// Search-and-pick input bound to the controlled ingredient vocabulary.
// The server ranks suggestions: name/alias -> typo-tolerant -> encoder similarity (only if nothing else matched).
const MATCH_NOTES = {alias: 'common spelling', typo: 'did you mean?', semantic: 'similar meaning'};

export default function IngredientPicker({id, label, hint, value, onChange, labels, purpose = 'have', placeholder, disabled}) {
  const [query, setQuery] = useState('');
  const [items, setItems] = useState([]);
  const [status, setStatus] = useState('idle');
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const input = useRef(null);
  const listId = id + '-options';
  const nameOf = x => labels[x] || x.replaceAll('_', ' ');
  const visible = items.filter(item => !value.includes(item.id));

  useEffect(() => {
    const q = query.trim();
    if (!q) { setItems([]); setStatus('idle'); return undefined; }
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      setStatus('loading');
      try {
        const response = await fetch('/api/ingredients/suggest?' + new URLSearchParams({q, purpose, limit: '8'}), {signal: controller.signal});
        const data = await response.json();
        if (!response.ok) throw Error('unavailable');
        setItems(data.suggestions); setActive(0); setStatus('done');
      } catch (e) {
        if (e.name !== 'AbortError') { setItems([]); setStatus('error'); }
      }
    }, 150);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [query, purpose]);

  function add(item) {
    onChange([...value, item.id]);
    setQuery(''); setItems([]); setStatus('idle'); setActive(0);
    input.current?.focus();
  }
  function remove(itemId) { onChange(value.filter(x => x !== itemId)); }
  function keyDown(e) {
    if (e.key === 'ArrowDown' && visible.length) { e.preventDefault(); setOpen(true); setActive(i => (i + 1) % visible.length); }
    else if (e.key === 'ArrowUp' && visible.length) { e.preventDefault(); setActive(i => (i - 1 + visible.length) % visible.length); }
    else if (e.key === 'Enter') {
      if (query.trim()) e.preventDefault();            // never submit the form with half-typed text
      if (open && visible[active]) add(visible[active]);
    } else if (e.key === 'Escape') setOpen(false);
    else if (e.key === 'Backspace' && !query && value.length) remove(value[value.length - 1]);
  }

  const showList = open && query.trim() && status !== 'idle';
  return <div className="ingredient-picker">
    <label htmlFor={id}>{label}</label>
    <div className={'picker-box' + (disabled ? ' disabled' : '')} onClick={() => input.current?.focus()}>
      {value.map(x => <span className="chip" key={x}>{nameOf(x)}<button type="button" aria-label={'Remove ' + nameOf(x)} disabled={disabled} onClick={e => { e.stopPropagation(); remove(x); }}>×</button></span>)}
      <input ref={input} id={id} type="text" role="combobox" autoComplete="off" maxLength={80} disabled={disabled}
        aria-expanded={Boolean(showList && visible.length)} aria-controls={listId} aria-autocomplete="list"
        aria-activedescendant={showList && visible[active] ? `${listId}-${active}` : undefined}
        placeholder={value.length ? 'Add another…' : placeholder} value={query}
        onChange={e => { setQuery(e.target.value); setOpen(true); }} onKeyDown={keyDown}
        onFocus={() => setOpen(true)} onBlur={() => setTimeout(() => setOpen(false), 120)}/>
    </div>
    {showList && <ul className="picker-options" id={listId} role="listbox" aria-label={label + ' suggestions'}>
      {visible.map((item, i) => <li key={item.id} id={`${listId}-${i}`} role="option" aria-selected={i === active}
        className={i === active ? 'active' : ''} onMouseDown={e => { e.preventDefault(); add(item); }} onMouseEnter={() => setActive(i)}>
        <span>{item.label}</span>{MATCH_NOTES[item.match] && <small>{MATCH_NOTES[item.match]}</small>}</li>)}
      {status === 'loading' && !visible.length && <li className="picker-empty" role="presentation">Searching…</li>}
      {status === 'done' && !visible.length && <li className="picker-empty" role="presentation">{items.length ? 'Already added.' : 'No matching ingredient in our list. Try a more common name.'}</li>}
      {status === 'error' && <li className="picker-empty" role="presentation">Ingredient search is unavailable. Please try again shortly.</li>}
    </ul>}
    {hint && <p className="hint">{hint}</p>}
  </div>;
}
