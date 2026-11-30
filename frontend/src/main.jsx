import React, {useEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import './styles.css';
import PhotoUpload from './PhotoUpload';
import IngredientPhotos from './IngredientPhotos';
import IngredientPicker from './IngredientPicker';

// Dish types assigned at import from Food.com categories/keywords/titles (heuristic labels).
const mealTypes = {main:'Main dishes & sides',breakfast:'Breakfast',dessert:'Desserts',beverage:'Drinks',bread:'Breads & baking',any:'Any type'};
const percent = x => Math.round((x ?? 0) * 100) + '%';
async function api(path, body) {
  const response = await fetch('/api/'+path, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  let data;
  try { data = await response.json(); } catch { throw new Error('The kitchen is temporarily unavailable. Please try again shortly.'); }
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Check your ingredients and enter a cooking time between 1 and 1,440 minutes.');
  return data;
}
function App() {
  // Ingredient lists hold vocabulary IDs chosen in the picker, never free text.
  const [ingredients,setIngredients]=useState(['egg','tomato','cooked_rice']);
  const [minutes,setMinutes]=useState(30), [cuisine,setCuisine]=useState('chinese_home_style');
  const [excluded,setExcluded]=useState([]), [servings,setServings]=useState(1);
  const [mealType,setMealType]=useState('main'), [focus,setFocus]=useState('any'), [craving,setCraving]=useState('');
  const [labels,setLabels]=useState({});
  const label = x => labels[x] || x.replaceAll('_', ' ');
  // Dish categories = the CNN's 101 Food-101 classes, served by the backend (no hard-coded list here).
  const [dishes,setDishes]=useState([]);
  const dishName = id => dishes.find(d=>d.id===id)?.label || id.replaceAll('_',' ');
  useEffect(()=>{fetch('/api/dish-categories').then(r=>{if(!r.ok)throw Error();return r.json();}).then(setDishes).catch(()=>{});},[]);
  useEffect(()=>{fetch('/api/ingredients').then(r=>{if(!r.ok)throw Error();return r.json();}).then(data=>setLabels(Object.fromEntries(data.ingredients.map(i=>[i.id,i.label])))).catch(()=>{});},[]);
  const [results,setResults]=useState(null), [selected,setSelected]=useState(null);
  const [busy,setBusy]=useState(false), [error,setError]=useState('');
  const [explanation,setExplanation]=useState(''), [detailBusy,setDetailBusy]=useState(false);
  const [imageError,setImageError]=useState('');
  const [image,setImage]=useState(null), [imageJob,setImageJob]=useState(null);
  const [dataset,setDataset]=useState('real'), [dishCategory,setDishCategory]=useState('');
  const [photo,setPhoto]=useState(null), [predictions,setPredictions]=useState([]);
  const [photoError,setPhotoError]=useState(''), [photoBusy,setPhotoBusy]=useState(false);
  const [datasetNotice,setDatasetNotice]=useState('Every recipe keeps its original source, so you can explore it with confidence.');
  useEffect(()=>()=>{if(photo) URL.revokeObjectURL(photo);},[photo]);
  // Photo and ingredient-photo searches live above/below the results, so bring the results into view.
  const resultsRef=useRef(null), detailRef=useRef(null);
  const [resultsFor,setResultsFor]=useState('');
  const reveal=ref=>requestAnimationFrame(()=>{const el=ref.current;if(!el)return;const top=el.getBoundingClientRect().top;if(top<0||top>window.innerHeight*.5)el.scrollIntoView({behavior:'smooth',block:'start'});});
  useEffect(()=>{if(selected)reveal(detailRef);},[selected?.recipe_id]);
  async function classify(file) {
    if(!file) return;
    setPredictions([]);setPhotoError('');
    if(!['image/jpeg','image/png','image/webp'].includes(file.type)){setPhotoError('Please choose a JPG, PNG, or WebP photo.');return;}
    if(file.size>5*1024*1024){setPhotoError('Please choose an image smaller than 5 MB.');return;}
    setPhoto(URL.createObjectURL(file));setPhotoBusy(true);
    try {
      const response=await fetch('/api/classify-food',{method:'POST',headers:{'Content-Type':file.type||'application/octet-stream'},body:file});
      const data=await response.json();
      if(!response.ok) throw new Error(data.detail||'We could not recognize this photo. Please try another.');
      setPredictions(data.predictions);
      if(data.low_confidence) setPhotoError('This match is uncertain. Please confirm the dish or try another photo.');
    } catch(e){setPhotoError(e.message);} finally{setPhotoBusy(false);}
  }
  function validatePreferences() {
    if(!Number.isInteger(Number(minutes)) || Number(minutes)<1 || Number(minutes)>1440){setError('Enter a cooking time between 1 and 1,440 minutes.');return false;}
    if(!Number.isInteger(Number(servings)) || Number(servings)<1 || Number(servings)>20){setError('Choose between 1 and 20 people at the table.');return false;}
    return true;
  }
  async function searchByPhoto(category) {
    if(!validatePreferences()) return;
    setDishCategory(category);setDataset('real');setResultsFor(dishName(category));reveal(resultsRef);setBusy(true);setError('');setSelected(null);setImage(null);setImageJob(null);setExplanation('');
    try {const data=await api('recommend',{ingredients:[],dish_category:category,dataset:'real',meal_type:'any',max_cooking_time:Number(minutes),excluded_ingredients:excluded,cuisine:'any',servings:Number(servings),focus,top_k:3});setResults(data.recommendations);setDatasetNotice('Recipes follow the dish you confirmed; your pantry list is not used, because a photo does not tell us what you have. To prefer recipes you can make now, add ingredients on the left and search again — the dish stays selected. Time limit, exclusions and eating focus still apply.');}
    catch(e){setError(e.message);}finally{setBusy(false);}
  }
  async function search(event) {
    event.preventDefault();
    if(!validatePreferences()) return;
    if(!ingredients.length&&!dishCategory&&!craving.trim()){setError('Add an ingredient, choose a dish category or describe what you feel like eating.');return;}
    setResultsFor(dishCategory?dishName(dishCategory):'');reveal(resultsRef);setBusy(true);setError('');setSelected(null);setExplanation('');setImageError('');setImage(null);setImageJob(null);
    try {const data=await api('recommend',{ingredients,max_cooking_time:Number(minutes),cuisine,servings:Number(servings),excluded_ingredients:excluded,meal_type:dishCategory?'any':mealType,focus,craving:craving.trim()||null,top_k:3,dataset,dish_category:dishCategory||null});setResults(data.recommendations);const described=data.craving?(data.semantic_status==='used'?`Ranked by how closely each recipe matches “${data.craving}” (DistilRoBERTa sentence encoder), within your time limit and exclusions. `:'Description matching is unavailable right now, so recipes use ingredient rules only. '):'';setDatasetNotice(described+(dataset==='real'?'Original Food.com recipes with source links and steps. Ingredient names and quantities may need checking.':'This selection includes clearly labeled project examples. Check each recipe’s source.'));}
    catch(e){setError(e.message);} finally{setBusy(false);}
  }
  async function confirmedIngredients(values) {
    if(!validatePreferences()) return;
    setIngredients(values);setDishCategory('');setDataset('real');setResultsFor('');reveal(resultsRef);setBusy(true);setError('');setSelected(null);setImage(null);setImageJob(null);setExplanation('');
    try {const data=await api('recommend',{ingredients:values,max_cooking_time:Number(minutes),excluded_ingredients:excluded,cuisine:'any',servings:Number(servings),focus,top_k:3,dataset:'real',meal_only:true});setResults(data.recommendations);setDatasetNotice('Meal suggestions exclude obvious desserts, drinks, standalone sauces and single-ingredient records. Recipes use the ingredients you confirmed from your photos and corrections. Recognition suggestions can be incomplete.');}
    catch(e){setError(e.message);}finally{setBusy(false);}
  }
  async function explain() {
    setDetailBusy(true);setExplanation('');
    try {const data=await api('explain',{recipe_id:selected.recipe_id});setExplanation((data.is_llm_generated ? 'AI-generated notes — please check the original recipe: ' : 'Recipe notes: ') + data.text);} catch(e){setExplanation(e.message);} finally{setDetailBusy(false);}
  }
  async function generate() {
    setDetailBusy(true);setImageError('');setImage(null);setImageJob(null);
    try {
      let response=await fetch('/api/image-jobs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({recipe_id:selected.recipe_id})});
      let job=await response.json();
      if(!response.ok)throw Error(job.detail||'Image generation is unavailable.');
      setImageJob(job);
      for(let attempt=0;attempt<180;attempt+=1){
        if(job.status==='completed'){setImage(job.result);return;}
        if(job.status==='failed'||job.status==='cancelled')throw Error(job.error||`Image job ${job.status}.`);
        await new Promise(resolve=>setTimeout(resolve,1000));
        response=await fetch('/api/image-jobs/'+job.job_id);
        job=await response.json();
        if(!response.ok)throw Error(job.detail||'Could not check the image job.');
        setImageJob(job);
      }
      throw Error('Image generation is still running. Check again later.');
    } catch(e){setImageError(e.message);} finally{setDetailBusy(false);}
  }
  async function cancelImageJob(){
    if(!imageJob?.job_id)return;
    try{const response=await fetch('/api/image-jobs/'+imageJob.job_id,{method:'DELETE'});const data=await response.json();if(!response.ok)throw Error(data.detail||'Could not cancel the image job.');setImageJob(data);}
    catch(e){setImageError(e.message);}
  }
  return <><header><a className="brand" href="/" aria-label="Pantry Studio home"><span className="brand-mark" aria-hidden="true">♧</span><span>Pantry Studio<small>YOUR EVERYDAY KITCHEN</small></span></a><span className="edition">A little comfort, one meal at a time <span aria-hidden="true">♡</span></span></header>
    <main><section className="hero"><div><p className="eyebrow">A LITTLE PANTRY, A LOT OF LOVE.</p><h1>Simple ingredients.<br/>A little <span className="warm-word">everyday joy.</span></h1><p className="intro">Good food starts with what you have.<br/>Tell us what’s in your fridge. Let’s make something lovely.</p><div className="tags"><span>✦ Make the most of your pantry</span><span>♡ Make a little time for yourself</span></div></div><aside className="hero-art" aria-label="A warm kitchen illustration with a bowl of rice and fresh ingredients"><div className="steam" aria-hidden="true"><i/><i/><i/></div><div className="plate" aria-hidden="true"><span>🍅</span><span>🍚</span><span>🌿</span></div><span className="art-note note-one">A little freshness</span><span className="art-note note-two">Made with care ♡</span><p>Life gets busy.<br/>There’s always time for a little comfort.</p><small>MADE WITH A LITTLE LOVE</small></aside></section>
    <IngredientPhotos onConfirm={confirmedIngredients} disabled={busy||photoBusy} labels={labels}/>
    <section className="photo-section"><div className="photo-heading"><p className="eyebrow">A PHOTO, A LITTLE INSPIRATION</p><h2>Found a dish you love?<br/> Bring the inspiration home.</h2><p>A little inspiration from a photo.<br/> A lovely reason to start cooking.</p><span className="supported-label">{dishes.length||101} DISHES WE KNOW</span><details className="dish-list"><summary>See every dish</summary><div className="dish-chips">{dishes.map(d=><span key={d.id}>{d.label}</span>)}</div></details></div><div className="photo-upload-panel"><PhotoUpload photo={photo} busy={photoBusy} disabled={photoBusy||busy} onFile={classify} onClear={()=>{setPhoto(null);setPredictions([]);setPhotoError('');}}/>{photoError&&<p className="error" role="alert">{photoError}</p>}{predictions.length>0&&<><p className="prediction-heading">Which dish looks right? You decide.</p><div className="prediction-list">{predictions.map(p=><button key={p.label} type="button" disabled={busy||photoBusy} onClick={()=>searchByPhoto(p.label)}><span>{dishName(p.label)}</span><small>{(p.confidence*100).toFixed(1)}%</small><span aria-hidden="true">→</span></button>)}</div></>}<p className="photo-disclaimer">Recognition covers the 101 Food-101 dish types. Other foods may receive an incorrect label. Please confirm or correct the match; a photo cannot identify every ingredient.</p></div></section>
    <section className="workspace"><form onSubmit={search} noValidate><div className="section-top"><span className="eyebrow">WHAT’S IN YOUR KITCHEN</span><span>01 / 03</span></div><h2>What’s in your kitchen?</h2><label htmlFor="dataset">Recipe collection</label><select id="dataset" value={dataset} onChange={e=>setDataset(e.target.value)}><option value="real">Original Food.com recipes</option><option value="demo">Project examples</option><option value="all">All recipes (sources labeled)</option></select><label htmlFor="meal-type">What are you making?</label><select id="meal-type" value={mealType} onChange={e=>setMealType(e.target.value)} disabled={Boolean(dishCategory)}>{Object.entries(mealTypes).map(([key,name])=><option key={key} value={key}>{name}</option>)}</select>{dishCategory&&<p className="hint">A confirmed dish category searches every dish type.</p>}<label htmlFor="category">Dish category (you can change it)</label><select id="category" value={dishCategory} onChange={e=>setDishCategory(e.target.value)}><option value="">Any dish</option>{dishes.map(d=><option key={d.id} value={d.id}>{d.label}</option>)}</select><IngredientPicker id="ingredients" label="Ingredients you have" value={ingredients} onChange={setIngredients} labels={labels} disabled={busy} placeholder="Search: eggs, tomatoes, cooked rice…" hint="Pick ingredients from the list. Cooked and uncooked rice are separate choices. Salt, black pepper, water, oil, olive oil and sugar are assumed to be in your pantry."/><div className="fields"><div><label htmlFor="minutes">Time available · minutes</label><input id="minutes" type="number" min="1" max="1440" required value={minutes} onChange={e=>setMinutes(e.target.value)}/></div><div><label htmlFor="servings">People at the table</label><input id="servings" type="number" min="1" max="20" required value={servings} onChange={e=>setServings(e.target.value)}/></div></div><label htmlFor="cuisine">Your favorite flavors</label><select id="cuisine" value={cuisine} onChange={e=>setCuisine(e.target.value)}><option value="chinese_home_style">Chinese home-style</option><option value="italian">Italian</option><option value="any">Any cuisine</option></select><label htmlFor="focus">Eating focus</label><select id="focus" value={focus} onChange={e=>setFocus(e.target.value)}><option value="any">No preference</option><option value="balanced">Balanced plate (protein, vegetables, grains)</option><option value="protein">More protein</option><option value="plants">More vegetables &amp; beans</option></select>{focus!=='any'&&<p className="hint">A gentle preference based on ingredient names, not nutrition data. It reorders recipes and never hides any.</p>}<label htmlFor="craving">Anything you’re in the mood for? (optional)</label><input id="craving" type="text" maxLength={200} value={craving} onChange={e=>setCraving(e.target.value)} placeholder="e.g. a light soup, something spicy, a quick breakfast"/>{craving.trim()&&<p className="hint">Your words reorder recipes by meaning. Time limit and exclusions still decide what can appear.</p>}<IngredientPicker id="excluded" purpose="exclude" label="Ingredients to leave out" value={excluded} onChange={setExcluded} labels={labels} disabled={busy} placeholder="For example: peanuts, eggs"/><button className="primary" disabled={busy}>{busy?'Finding something lovely…':'Let’s find something delicious →'}</button>{error&&<p role="alert" className="error">{error}</p>}<p className="hint">Exclusions match listed ingredients only and cannot guarantee allergy safety.</p></form>
    <div className="results" id="recipe-ideas" ref={resultsRef} aria-live="polite"><div className="section-top"><span className="eyebrow">SOMETHING GOOD IS COOKING</span><span>{results ? results.length+' recipe ideas':'Ready when you are'}</span></div><h2>{resultsFor?`${resultsFor} recipes for your table`:'A little inspiration for your table'}</h2>{busy?<div className="empty"><span>✳</span><h3>{resultsFor?`Finding ${resultsFor.toLowerCase()} recipes…`:'Finding something lovely…'}</h3></div>:results===null?<div className="empty"><span>✳</span><h3>Make an ordinary day a little delicious</h3><p>Tell us what you have on hand.<br/>We’ll find a few recipes that fit your day.</p></div>:results.length===0?<div className="empty"><h3>Nothing on the menu just yet</h3><p>Try adding ingredients, allowing more time, or adjusting your exclusions.</p></div>:results.map((recipe,index)=><button type="button" className={'recipe '+(selected?.recipe_id===recipe.recipe_id?'active':'')} key={recipe.recipe_id} onClick={()=>{setSelected(recipe);setExplanation('');setImageError('');setImage(null);setImageJob(null);}}><span className="recipe-index">0{index+1}</span><div><div className="recipe-meta">{recipe.total_minutes} MIN{recipe.source_total_minutes!=null&&<em title={`Food.com lists ${recipe.source_total_minutes} min, but the steps include at least ${recipe.total_minutes} min (cooking or waiting).`}> · FROM STEPS</em>} <span>·</span> {(mealTypes[recipe.meal_type]||'').toUpperCase()} <span>·</span> Original yield: {recipe.servings ?? "not specified"} servings</div><h3>{recipe.title}</h3><p>On hand: {recipe.available_ingredients.map(label).join(', ')||'No ingredients provided or matched'}</p><p className="missing">Still needed: {recipe.missing_ingredients.map(label).join(', ')||'You have everything listed'}</p>{recipe.pantry_assumed?.length>0&&<p className="pantry-note">Pantry basics assumed: {recipe.pantry_assumed.map(label).join(', ')}</p>}<small>{recipe.recipe_id.startsWith("foodcom-")?"Food.com original":"Project examples"} · uses {percent(recipe.match_factors.ingredient_usage)} of your ingredients · you have {percent(recipe.match_factors.ingredient_coverage)} of the recipe {recipe.match_factors.semantic_relative!=null&&` · matches your description ${percent(recipe.match_factors.semantic_relative)}`} · score {recipe.final_score.toFixed(2)}</small></div><span>↗</span></button>)}<div className="notice">{datasetNotice} Please check the ingredients and original instructions before cooking.</div></div></section>
    {selected&&<section className="detail" ref={detailRef}><div className="section-top"><span className="eyebrow">FROM PANTRY TO PLATE</span><span>Recipe details</span></div><h2>{selected.title}</h2><p className="hint">Total time: {selected.total_minutes} min{selected.source_total_minutes!=null&&` (Food.com lists ${selected.source_total_minutes} min; the steps include at least ${selected.total_minutes} min of cooking or waiting, so we use that)`} · Source: {selected.source} · Original yield: {selected.servings ?? "not specified"} servings · Your table:  {servings}  people. Quantities have not been rescaled.</p>{selected.source_url&&<a href={selected.source_url} target="_blank" rel="noreferrer">Visit the original Food.com recipe ↗</a>}<div className="detail-grid"><div><h3>What you’ll need</h3><ul>{selected.ingredient_items.map((item,index)=><li key={index}>{item.source_name||label(item.name)} <span>{item.quantity} {item.unit}</span></li>)}</ul><p className="hint">Match factors: {Object.entries(selected.match_factors).map(([key,value])=>`${key}: ${value.toFixed(2)}`).join(" · ")}. These initial weights have not been validated.</p></div><div><h3>Let’s get cooking</h3><ol>{selected.steps.map((step,i)=><li key={i}>{step}</li>)}</ol><div className="actions"><button disabled={detailBusy} onClick={explain}>A few recipe notes</button><button disabled={detailBusy} onClick={generate}>Imagine this dish</button>{imageJob?.status==='queued'&&<button onClick={cancelImageJob}>Cancel queued image</button>}</div>{imageJob&&['queued','running'].includes(imageJob.status)&&<p className="hint" aria-live="polite">Image job: {imageJob.status}. {imageJob.status==='running'?'Running local generation cannot be interrupted safely.':'You can cancel while it is waiting.'}</p>}{explanation&&<p className="notice">{explanation}</p>}{image&&<figure><img src={image.url} alt="AI-generated dish concept" style={{maxWidth:"100%"}}/><figcaption>AI-generated concept · {image.model}{image.prompt&&<details><summary>Prompt ({({llm:"written by the LLM",llm_cached:"written by the LLM, cached",rules:"rule-based fallback",record:"from the recipe record"})[image.prompt_source]||"unknown source"})</summary>{image.prompt}</details>}</figcaption></figure>}{imageError&&<p role="alert" className="error">{imageError}</p>}</div></div></section>}
    <footer><span>Pantry Studio <span aria-hidden="true">♡</span> A little taste of home, in every meal.</span><span>PANTRY STUDIO · TAKE YOUR TIME. EAT WELL.</span></footer></main></>;
}
createRoot(document.getElementById('root')).render(<App/>);
