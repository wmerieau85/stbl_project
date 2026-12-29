/**
 * Menu « STBL » du classeur : lance les commandes Python sur GitHub Actions (workflow stbl-run.yml).
 *
 * Installation : Extensions > Apps Script, coller ce fichier, enregistrer, recharger le classeur,
 * puis STBL > Maintenance > Configurer le jeton GitHub (jeton à accès fin, dépôt stbl_project seul,
 * droit « Actions : lecture et écriture »). Le jeton est gardé dans les propriétés du script, jamais
 * dans une cellule.
 *
 * Chaque lancement ajoute une ligne à l'onglet runs (statut « demandé ») ; le traitement GitHub la met
 * à jour : en cours, puis OK / erreur, durée, lien vers le log, dernières lignes en cas d'erreur.
 * Après le lancement, le menu suit cette ligne (WAIT_SECONDS au plus : un script Apps Script est limité à
 * 6 minutes) et affiche le résultat : message en bas à droite si OK, fenêtre en cas d'erreur.
 *
 * Page web : doGet affiche la page que Python dépose dans l'onglet web (scripts/web.py) ; ses boutons appellent
 * webRefresh, webSimulate, webStatus et webHtml. À déployer une fois :
 * Déployer > Nouveau déploiement > Application Web, exécuter en tant que « Moi », accès « Moi uniquement ».
 */

var GITHUB = {owner: 'wmerieau85', repo: 'stbl_project', workflow: 'stbl-run.yml', ref: 'main'};
var RUNS_TAB = 'runs';
var SETTINGS_TAB = 'settings';
var WEB_TAB = 'web';          // page web encodée en base64 (scripts/web.py)
var BOARD_TAB = 'board';
// bloc Moves (manual) de board : mon côté et l'autre manager (effectif = liste affichée sous le nom)
var BOARD = {
  mine: {manager: 'B257', roster: 'B258:B270', players: 'B271:B274'},
  theirs: {manager: 'U257', roster: 'U258:U270', players: 'U271:U274'}
};
var MORNING_HOUR = 10;        // rafraîchissement du matin : 10 h, heure de Paris (Google : à 15 min près)
var RUNS_HEADER = ['Clé', 'Demandé le', 'Menu', 'Statut', 'Début', 'Fin', 'Durée (s)', 'Log', 'Détail'];
var TOKEN_PROPERTY = 'GITHUB_TOKEN';
var WAIT_SECONDS = 330;       // suivi du traitement après le lancement (limite Apps Script : 6 minutes)
var POLL_SECONDS = 5;         // relecture de la ligne de l'onglet runs
var PROGRESS_SECONDS = 30;    // message « en cours » toutes les 30 s
var TEAM_PLAYERS = 4;         // joueurs par côté : 4 cases dans board, lignes Player 1 à 4 de settings
var RUNNING_MINUTES = 20;     // au-delà, un lancement resté « en cours » n'en bloque plus un autre (page web)
var NO_WAIT = ['draft_watch'];  // traitements continus : pas de suivi

// code (scripts/run.py) -> libellé du menu
var LABELS = {
  projections_update: 'Projections > Mise à jour',
  projections_recalc: 'Projections > Recalcul seul',
  lottery_draw: 'Draft > Tirage lottery',
  draft_reco: 'Draft > Reco',
  draft_watch: 'Draft > Watch',
  yahoo_draft: 'Draft > Yahoo Draft',
  yahoo_rankings: 'Draft > Yahoo Rankings',
  yahoo_rosters: 'Yahoo > MàJ rosters',
  yahoo_stats: 'Yahoo > Standings + Team Log',
  season_update: 'Saison > Projections',
  season_moves: 'Chercher des mouvements',
  season_simulate: 'Simuler un mouvement',
  season_analysis: 'Saison > Analyse draft / à date',
  season_all: 'Tout rafraîchir',
  history_snapshot: 'Maintenance > Photo des sources',
  sources_accuracy: 'Maintenance > Pertinence des sources',
  settings_check: 'Maintenance > Contrôle settings',
  settings_complete: 'Maintenance > Compléter settings'
};

function onOpen() {
  var ui = SpreadsheetApp.getUi();
  ui.createMenu('STBL')
    .addItem('Tout rafraîchir', 'run_season_all')
    .addItem('Chercher des mouvements', 'run_season_moves')
    .addItem('Simuler un mouvement', 'run_season_simulate')
    .addSeparator()
    .addSubMenu(ui.createMenu('Étape par étape')
      .addItem('Projections : mise à jour', 'run_projections_update')
      .addItem('Projections : recalcul seul', 'run_projections_recalc')
      .addItem('Yahoo : rosters', 'run_yahoo_rosters')
      .addItem('Yahoo : standings + Team Log', 'run_yahoo_stats')
      .addItem('Saison : projections', 'run_season_update')
      .addItem('Saison : analyse draft / à date', 'run_season_analysis'))
    .addSubMenu(ui.createMenu('Draft')
      .addItem('Tirage lottery', 'run_lottery_draw')
      .addItem('Reco', 'run_draft_reco')
      .addItem('Watch', 'run_draft_watch')
      .addItem('Arrêter le watch', 'stopWatch')
      .addSeparator()
      .addItem('Yahoo Draft', 'run_yahoo_draft')
      .addItem('Yahoo Rankings', 'run_yahoo_rankings'))
    .addSubMenu(ui.createMenu('Maintenance')
      .addItem('Contrôle settings', 'run_settings_check')
      .addItem('Compléter settings', 'run_settings_complete')
      .addItem('Photo des sources', 'run_history_snapshot')
      .addItem('Pertinence des sources', 'run_sources_accuracy')
      .addItem('Dernier lancement', 'lastRun')
      .addSeparator()
      .addItem('Activer le rafraîchissement du matin', 'enableMorning')
      .addItem('Désactiver le rafraîchissement du matin', 'disableMorning')
      .addItem('Configurer le jeton GitHub', 'configureToken'))
    .addToUi();
}

function run_projections_update() { launch_('projections_update'); }
function run_projections_recalc() { launch_('projections_recalc'); }
function run_lottery_draw() {
  var ui = SpreadsheetApp.getUi();
  if (ui.alert('Tirage lottery', 'Lancer le tirage (boules générées et tirage écrit dans le classeur) ?',
               ui.ButtonSet.YES_NO) === ui.Button.YES) {
    launch_('lottery_draw');
  }
}
function run_draft_reco() { launch_('draft_reco'); }
function run_draft_watch() { launch_('draft_watch'); }
function run_yahoo_draft() { launch_('yahoo_draft'); }
function run_yahoo_rankings() { launch_('yahoo_rankings'); }
function run_yahoo_rosters() { launch_('yahoo_rosters'); }
function run_yahoo_stats() { launch_('yahoo_stats'); }
function run_season_update() { launch_('season_update'); }
function run_season_moves() { launch_('season_moves'); }
function run_season_simulate() { launch_('season_simulate'); }
function run_season_analysis() { launch_('season_analysis'); }
function run_season_all() { launch_('season_all'); }
function run_history_snapshot() { launch_('history_snapshot'); }
function run_sources_accuracy() { launch_('sources_accuracy'); }
function run_settings_check() { launch_('settings_check'); }
function run_settings_complete() { launch_('settings_complete'); }

function token_() {
  var token = PropertiesService.getScriptProperties().getProperty(TOKEN_PROPERTY);
  if (!token) {
    throw new Error('Jeton GitHub absent : STBL > Maintenance > Configurer le jeton GitHub.');
  }
  return token;
}

function github_(method, path, payload) {
  var options = {
    method: method,
    muteHttpExceptions: true,
    headers: {
      Authorization: 'Bearer ' + token_(),
      Accept: 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2022-11-28'
    }
  };
  if (payload) {
    options.contentType = 'application/json';
    options.payload = JSON.stringify(payload);
  }
  var url = 'https://api.github.com/repos/' + GITHUB.owner + '/' + GITHUB.repo + path;
  var response = UrlFetchApp.fetch(url, options);
  var text = response.getContentText();
  return {code: response.getResponseCode(), body: text ? JSON.parse(text) : {}};
}

function runsSheet_() {
  var book = SpreadsheetApp.getActive();
  var sheet = book.getSheetByName(RUNS_TAB);
  if (!sheet) {
    sheet = book.insertSheet(RUNS_TAB);
    sheet.getRange(1, 1, 1, RUNS_HEADER.length).setValues([RUNS_HEADER]).setFontWeight('bold');
    sheet.setFrozenRows(1);
  }
  return sheet;
}

function now_(format) {
  return Utilities.formatDate(new Date(), 'Europe/Paris', format || 'yyyy-MM-dd HH:mm:ss');
}

// ajoute la ligne du journal et demande le traitement à GitHub ; sans fenêtre (utilisable par un déclencheur)
function dispatch_(code) {
  var key = now_('yyyyMMdd-HHmmss') + '-' + code;
  var sheet = runsSheet_();
  var row = sheet.getLastRow() + 1;
  sheet.getRange(row, 1, 1, 4).setValues([[key, now_(), LABELS[code], 'demandé']]);
  var error = '';
  try {
    var result = github_('post', '/actions/workflows/' + GITHUB.workflow + '/dispatches',
                         {ref: GITHUB.ref, inputs: {command: code, key: key}});
    if (result.code !== 204) {
      error = 'GitHub a refusé le lancement (' + result.code + ') : ' + (result.body.message || '');
    }
  } catch (e) {
    error = String(e.message || e);
  }
  if (error) {
    sheet.getRange(row, 4).setValue('refusé');
    sheet.getRange(row, 9).setValue(error);
  }
  return {sheet: sheet, row: row, key: key, error: error};
}

function launch_(code) {
  var label = LABELS[code];
  var run = dispatch_(code);
  if (run.error) {
    SpreadsheetApp.getUi().alert(run.error);
  } else if (NO_WAIT.indexOf(code) >= 0) {
    SpreadsheetApp.getActive().toast(label + ' : lancé (suivi dans l\'onglet ' + RUNS_TAB + ').', 'STBL', 8);
  } else {
    SpreadsheetApp.getActive().toast(label + ' : lancé, je te préviens quand c\'est fini.', 'STBL', 8);
    wait_(run.sheet, run.row, run.key, label);
  }
}

// --- page web : ligne 1 de l'onglet web = date et longueur du texte, puis un morceau par ligne

function doGet() {
  var html = webHtml() ||
    '<p style="font:16px sans-serif">Page pas encore prête : lance STBL &gt; Tout rafraîchir dans le ' +
    'classeur, ou recharge dans une minute si un lancement est en cours.</p>';
  return HtmlService.createHtmlOutput(html).setTitle('STBL')
    .addMetaTag('viewport', 'width=device-width, initial-scale=1');
}

// page complète, ou vide si l'onglet manque ou est en cours d'écriture
function webHtml() {
  var sheet = SpreadsheetApp.getActive().getSheetByName(WEB_TAB);
  var last = sheet ? sheet.getLastRow() : 0;
  if (last < 2) {
    return '';
  }
  var text = sheet.getRange(2, 1, last - 1, 1).getValues().map(function (r) { return r[0]; }).join('');
  if (text.length !== Number(sheet.getRange(1, 2).getValue())) {
    return '';
  }
  return Utilities.newBlob(Utilities.base64Decode(text)).getDataAsString('UTF-8');
}

function webRefresh() {
  return webLaunch_('season_all');
}

// écrit les deux managers et leurs joueurs dans board (bloc Moves (manual)), puis lance « Simuler un mouvement ».
// settings n'est jamais modifié : ses lignes Moves | Team 1 / Team 2 lisent ces cellules par formule.
function webSimulate(me, other, give, get) {
  var sides = [{manager: me, players: give, at: BOARD.mine}, {manager: other, players: get, at: BOARD.theirs}];
  var name = function (p) { return typeof p === 'string' && p.trim() && !/^[=+]/.test(p); };
  if (!sides.every(function (s) {
    return name(s.manager) && Array.isArray(s.players) && s.players.length > 0 && s.players.length <= TEAM_PLAYERS &&
           s.players.every(name);
  })) {
    return {error: 'Choisis un manager et 1 à ' + TEAM_PLAYERS + ' joueurs de chaque côté.'};
  }
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(10000)) {
    return {error: 'Un autre lancement est en préparation, réessaie dans un instant.'};
  }
  try {
    var running = running_();
    if (running) {
      return {error: running.label + ' est en cours : attends la fin avant de simuler.'};
    }
    var board = SpreadsheetApp.getActive().getSheetByName(BOARD_TAB);
    if (!board) {
      return {error: 'Onglet ' + BOARD_TAB + ' absent.'};
    }
    var before = sides.map(function (s) {
      return {manager: board.getRange(s.at.manager).getValue(), players: column_(board, s.at.players)};
    });
    var problem;
    try {
      problem = fillBoard_(board, sides);
    } catch (e) {                       // liste déroulante de board qui refuse une valeur
      problem = 'Écriture refusée dans ' + BOARD_TAB + ' : ' + e.message;
    }
    if (problem) {
      try {
        writeSides_(board, sides, before);
      } catch (e) {
        problem += ' Vérifie aussi le bloc Moves (manual) de ' + BOARD_TAB + ', pas entièrement remis en place.';
      }
      return {error: problem};
    }
    return webStart_('season_simulate');
  } finally {
    lock.releaseLock();
  }
}

function column_(sheet, range) {
  return sheet.getRange(range).getValues().map(function (r) { return String(r[0]).trim(); });
}

// managers d'abord : les listes déroulantes des joueurs suivent l'effectif affiché sous chaque manager
function writeManagers_(board, sides, values) {
  sides.forEach(function (s, i) {
    board.getRange(s.at.players).clearContent();
    board.getRange(s.at.manager).setValue(values[i].manager);
  });
  SpreadsheetApp.flush();
}

function writePlayers_(board, sides, values) {
  sides.forEach(function (s, i) {
    values[i].players.forEach(function (p, n) {
      if (p) {
        board.getRange(s.at.players).getCell(n + 1, 1).setValue(p);
      }
    });
  });
  SpreadsheetApp.flush();
}

function writeSides_(board, sides, values) {
  writeManagers_(board, sides, values);
  writePlayers_(board, sides, values);
}

// remplit board et vérifie que settings a suivi ; renvoie un message d'erreur, ou '' si tout est en place
function fillBoard_(board, sides) {
  writeManagers_(board, sides, sides);
  for (var i = 0; i < sides.length; i++) {
    var roster = column_(board, sides[i].at.roster);
    for (var j = 0; j < sides[i].players.length; j++) {
      if (roster.indexOf(sides[i].players[j]) < 0) {
        return sides[i].players[j] + ' n\'est pas dans l\'effectif de ' + sides[i].manager + ' dans ' + BOARD_TAB +
               ' : lance Tout rafraîchir.';
      }
    }
  }
  writePlayers_(board, sides, sides);
  var rows = SpreadsheetApp.getActive().getSheetByName(SETTINGS_TAB).getDataRange().getValues();
  for (var k = 0; k < sides.length; k++) {
    for (var n = 0; n < TEAM_PLAYERS; n++) {
      var section = 'Moves | Team ' + (k + 1);
      var row = settingRow_(rows, section, 'Player ' + (n + 1));
      if (!row || String(rows[row - 1][2]).trim() !== (sides[k].players[n] || '')) {
        return 'settings ne lit plus ' + BOARD_TAB + ' : remets la formule =' + BOARD_TAB + '!' +
               board.getRange(sides[k].at.players).getCell(n + 1, 1).getA1Notation() + ' sur la ligne ' + section +
               ' | Player ' + (n + 1) + ', puis réessaie.';
      }
    }
  }
  return '';
}

// état d'un lancement (ligne de l'onglet runs), en texte : google.script.run refuse les dates
function webStatus(key) {
  var sheet = runsSheet_();
  var last = sheet.getLastRow();
  var rows = last > 1 ? sheet.getRange(2, 1, last - 1, RUNS_HEADER.length).getValues() : [];
  for (var i = rows.length - 1; i >= 0; i--) {
    if (String(rows[i][0]) === String(key)) {
      return {status: String(rows[i][3]), seconds: String(rows[i][6]), detail: String(rows[i][8])};
    }
  }
  return {status: 'erreur', seconds: '', detail: 'Ligne du lancement absente de l\'onglet ' + RUNS_TAB + '.'};
}

// un lancement déjà en cours est suivi au lieu d'en ajouter un autre
function webLaunch_(code) {
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(10000)) {
    return {error: 'Un autre lancement est en préparation, réessaie dans un instant.'};
  }
  try {
    var running = running_();
    if (running && running.code !== code) {
      return {error: running.label + ' est en cours : attends la fin avant de relancer.'};
    }
    return running || webStart_(code);
  } finally {
    lock.releaseLock();
  }
}

function webStart_(code) {
  var run = dispatch_(code);
  SpreadsheetApp.flush();
  return run.error ? {error: run.error} : {key: run.key, code: code, label: LABELS[code]};
}

// dernier lancement non terminé (demandé ou en cours depuis moins de RUNNING_MINUTES), hors veille de draft
function running_() {
  var sheet = runsSheet_();
  var last = sheet.getLastRow();
  var first = Math.max(2, last - 9);
  var rows = last > 1 ? sheet.getRange(first, 1, last - first + 1, 4).getValues() : [];
  for (var i = rows.length - 1; i >= 0; i--) {
    var key = String(rows[i][0]);
    var code = key.slice(16);
    if (['demandé', 'en cours'].indexOf(String(rows[i][3])) < 0 || !LABELS[code] || NO_WAIT.indexOf(code) >= 0) {
      continue;
    }
    var asked = Utilities.parseDate(key.slice(0, 15), 'Europe/Paris', 'yyyyMMdd-HHmmss');
    if (Date.now() - asked.getTime() < RUNNING_MINUTES * 60000) {
      return {key: key, code: code, label: LABELS[code]};
    }
  }
  return null;
}

function settingRow_(rows, section, name) {
  for (var i = 0; i < rows.length; i++) {
    if (String(rows[i][0]).trim() === section && String(rows[i][1]).trim() === name) {
      return i + 1;
    }
  }
  return 0;
}

// --- rafraîchissement du matin : déclencheur Google, plus ponctuel que les tâches planifiées de GitHub

function morningRefresh() {
  if (activePhase_() === 'ros') {     // hors saison (étape draft) : rien à rafraîchir
    dispatch_('season_all');
  }
}

function activePhase_() {
  var sheet = SpreadsheetApp.getActive().getSheetByName(SETTINGS_TAB);
  var rows = sheet ? sheet.getDataRange().getValues() : [];
  for (var i = 0; i < rows.length; i++) {
    if (String(rows[i][1]).trim() === 'Actual Phase') {
      return String(rows[i][2]).trim().toLowerCase();
    }
  }
  return '';
}

function removeMorning_() {
  ScriptApp.getProjectTriggers().forEach(function (trigger) {
    if (trigger.getHandlerFunction() === 'morningRefresh') {
      ScriptApp.deleteTrigger(trigger);
    }
  });
}

function enableMorning() {
  removeMorning_();                   // jamais deux déclencheurs
  ScriptApp.newTrigger('morningRefresh').timeBased().everyDays(1).atHour(MORNING_HOUR).nearMinute(0)
    .inTimezone('Europe/Paris').create();
  SpreadsheetApp.getUi().alert('« ' + LABELS.season_all + ' » se lancera chaque matin vers ' + MORNING_HOUR +
                               ' h, à 15 min près (étape ros seulement).');
}

function disableMorning() {
  removeMorning_();
  SpreadsheetApp.getUi().alert('Rafraîchissement du matin désactivé.');
}

// suit la ligne `row` de l'onglet runs jusqu'à OK / erreur (ou WAIT_SECONDS) et affiche le résultat
function wait_(sheet, row, key, label) {
  var start = Date.now();
  var lastProgress = start;
  while ((Date.now() - start) / 1000 < WAIT_SECONDS) {
    Utilities.sleep(POLL_SECONDS * 1000);
    SpreadsheetApp.flush();
    var v = sheet.getRange(row, 1, 1, RUNS_HEADER.length).getValues()[0];
    if (String(v[0]) !== key) {
      return;                        // ligne déplacée (tri, suppression) : résultat dans l'onglet runs
    }
    var status = String(v[3]);
    if (status.indexOf('OK') === 0) {
      SpreadsheetApp.getActive().toast('✓ ' + label + ' : ' + status + (v[6] !== '' ? ' en ' + v[6] + ' s' : '') +
                                       '.', 'STBL', 15);
      return;
    }
    if (status === 'erreur' || status === 'arrêté') {
      SpreadsheetApp.getUi().alert('STBL : ' + label, status.toUpperCase() + (v[6] !== '' ? ' après ' + v[6] + ' s' : '') +
                                   (v[7] ? '\nLog : ' + v[7] : '') + (v[8] ? '\n\n' + v[8] : ''),
                                   SpreadsheetApp.getUi().ButtonSet.OK);
      return;
    }
    if ((Date.now() - lastProgress) / 1000 >= PROGRESS_SECONDS) {
      lastProgress = Date.now();
      var minutes = Math.round((Date.now() - start) / 60000);
      SpreadsheetApp.getActive().toast(label + ' : ' + (status === 'demandé' ? 'en attente de GitHub' : status) +
                                       ' (' + (minutes < 1 ? 'moins d\'1 min' : minutes + ' min') + ')…', 'STBL', 10);
    }
  }
  SpreadsheetApp.getActive().toast(label + ' : toujours en cours, résultat dans l\'onglet ' + RUNS_TAB + '.',
                                   'STBL', 15);
}

function stopWatch() {
  var cancelled = 0;
  ['in_progress', 'queued'].forEach(function (status) {
    var runs = github_('get', '/actions/workflows/' + GITHUB.workflow + '/runs?status=' + status + '&per_page=50');
    (runs.body.workflow_runs || []).forEach(function (run) {
      if (String(run.display_title || '').indexOf('draft_watch') === 0) {
        if (github_('post', '/actions/runs/' + run.id + '/cancel').code === 202) {
          cancelled++;
        }
      }
    });
  });
  var sheet = runsSheet_();
  var last = sheet.getLastRow();
  if (last > 1) {
    var values = sheet.getRange(2, 1, last - 1, 4).getValues();
    for (var i = 0; i < values.length; i++) {
      if (String(values[i][0]).indexOf('-draft_watch') > 0 && ['demandé', 'en cours'].indexOf(values[i][3]) >= 0) {
        sheet.getRange(i + 2, 4, 1, 3).setValues([['arrêté', sheet.getRange(i + 2, 5).getValue(), now_()]]);
      }
    }
  }
  SpreadsheetApp.getUi().alert(cancelled ? 'Watch arrêté.' : 'Aucun watch en cours.');
}

function lastRun() {
  var sheet = runsSheet_();
  var last = sheet.getLastRow();
  if (last < 2) {
    SpreadsheetApp.getUi().alert('Aucun lancement.');
    return;
  }
  var v = sheet.getRange(last, 1, 1, RUNS_HEADER.length).getValues()[0];
  var text = v[2] + '\nStatut : ' + v[3] + '\nDemandé le : ' + v[1] + (v[6] !== '' ? '\nDurée : ' + v[6] + ' s' : '') +
             (v[7] ? '\nLog : ' + v[7] : '') + (v[8] ? '\n\n' + v[8] : '');
  SpreadsheetApp.getUi().alert('Dernier lancement', text, SpreadsheetApp.getUi().ButtonSet.OK);
}

function configureToken() {
  var ui = SpreadsheetApp.getUi();
  var answer = ui.prompt('Jeton GitHub',
    'Jeton à accès fin (github.com > Settings > Developer settings > Fine-grained tokens), dépôt ' +
    GITHUB.repo + ' seul, droit Actions : lecture et écriture. Vide = supprimer le jeton.',
    ui.ButtonSet.OK_CANCEL);
  if (answer.getSelectedButton() !== ui.Button.OK) {
    return;
  }
  var value = answer.getResponseText().trim();
  var props = PropertiesService.getScriptProperties();
  if (value) {
    props.setProperty(TOKEN_PROPERTY, value);
    var check = github_('get', '/actions/workflows/' + GITHUB.workflow);
    ui.alert(check.code === 200 ? 'Jeton enregistré, accès au traitement GitHub vérifié.'
                                : 'Jeton enregistré, mais GitHub répond ' + check.code + ' : ' + (check.body.message || ''));
  } else {
    props.deleteProperty(TOKEN_PROPERTY);
    ui.alert('Jeton supprimé.');
  }
}
