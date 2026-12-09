const { test, expect } = require('@playwright/test');
const path = require('node:path');

const htmlPath = path.resolve('water-leak-finder/interface-v875/index.html');
const validFeature = (id='ADI-SUS-9001', lat=5.416, lon=-4.020) => ({
  type:'Feature', properties:{
    id, vv_delta_db_median:-2.4, vh_delta_db_median:-1.2, pixel_count:4,
    v873_valid_optical_sample_count:2, v873_valid_sentinel2_sample_count:1,
    v873_valid_landsat_sample_count:1
  }, geometry:{type:'Point',coordinates:[lon,lat]}
});
const upload = async (page, selector, name, data) => page.locator(selector).setInputFiles({
  name, mimeType:'application/json', buffer:Buffer.from(JSON.stringify(data))
});

test.beforeEach(async ({page}) => {
  await page.addInitScript(() => {
    const makeLayer = () => ({addTo(){return this},bindTooltip(){return this},on(){return this}});
    window.L = {
      map(){return {setView(){return this},fitBounds(){return this},removeLayer(){}}},
      tileLayer(){return makeLayer()},
      circleMarker(){return makeLayer()},
      latLngBounds(){return {pad(){return this}}}
    };
  });
  await page.goto('file://' + htmlPath);
});

test('affiche les 11 candidats provisoires sans certifier de GPS', async ({page}) => {
  await expect(page.locator('#nCandidates')).toHaveText('11');
  await expect(page.locator('#nGps')).toHaveText('0');
  await expect(page.locator('#candidateList .candidate')).toHaveCount(11);
  await expect(page.locator('.warning')).toContainText('pas des coordonnées GPS levées');
});

test('le filtre Tous réaffiche les candidats après un filtre restrictif', async ({page}) => {
  await page.locator('#optical').selectOption('3');
  await expect(page.locator('#candidateList .candidate')).toHaveCount(3);
  await page.locator('#optical').selectOption('all');
  await expect(page.locator('#candidateList .candidate')).toHaveCount(11);
});

test('importe un GeoJSON valide et affiche les propriétés', async ({page}) => {
  await upload(page,'#geoFile','valid.geojson',{type:'FeatureCollection',features:[validFeature()]});
  await expect(page.locator('#nCandidates')).toHaveText('1');
  await expect(page.locator('#candidateList')).toContainText('ADI-SUS-9001');
  await page.locator('#candidateList .candidate').click();
  await expect(page.locator('#detail')).toContainText('5.4160');
  await expect(page.locator('#detail')).toContainText('Non calculable');
});

test('rejette latitude hors limites sans remplacer la liste', async ({page}) => {
  page.on('dialog', d => d.accept());
  await upload(page,'#geoFile','bad.geojson',{type:'FeatureCollection',features:[validFeature('ADI-SUS-9002',95,-4.02)]});
  await expect(page.locator('#nCandidates')).toHaveText('11');
});

test('rejette les identifiants en doublon', async ({page}) => {
  page.on('dialog', d => d.accept());
  await upload(page,'#geoFile','duplicate.geojson',{type:'FeatureCollection',features:[validFeature(),validFeature()]});
  await expect(page.locator('#nCandidates')).toHaveText('11');
});

test('rejette les champs VV/VH/pixels manquants', async ({page}) => {
  page.on('dialog', d => d.accept());
  const f=validFeature(); delete f.properties.vv_delta_db_median;
  await upload(page,'#geoFile','missing.geojson',{type:'FeatureCollection',features:[f]});
  await expect(page.locator('#nCandidates')).toHaveText('11');
});

test('associe les observations JSON aux IDs connus et signale les inconnus', async ({page}) => {
  await upload(page,'#jsonFile','observations.json',{records:[
    {candidate_id:'ADI-SUS-0001'},{candidate_id:'ADI-SUS-0001'},
    {candidate_id:'ADI-SUS-9999'}
  ]});
  await expect(page.locator('#status')).toContainText('1 candidat(s) associé(s)');
  await expect(page.locator('#status')).toContainText('1 ligne(s) sans candidat correspondant');
  await page.locator('#candidateList .candidate').first().click();
  await expect(page.locator('#detail')).toContainText('Observations terrain importées');
  await expect(page.locator('#detail')).toContainText('2');
});

test('exporte un CSV avec indicateurs non certifiés', async ({page}) => {
  const downloadPromise=page.waitForEvent('download');
  await page.locator('#exportCsv').click();
  const download=await downloadPromise;
  expect(download.suggestedFilename()).toBe('adi-water-leak-v874-candidats.csv');
  const stream=await download.createReadStream();
  let csv=''; for await (const chunk of stream) csv+=chunk.toString('utf8');
  expect(csv).toContain('gps_certifie');
  expect(csv).toContain('non_calculable');
  expect(csv).toContain('ADI-SUS-0001');
});
