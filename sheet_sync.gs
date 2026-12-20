/**
 * 에필로그 봇 → 길드 혼테일 출석 시트 연동 (Apps Script 웹 앱)
 *
 * 설치: 출석 시트에서 확장 프로그램 → Apps Script → 이 코드 붙여 넣기 → KEY 바꾸기
 *       → 배포 → 새 배포 → 유형 '웹 앱', 실행 계정 '나', 액세스 '모든 사용자' → 배포 → 권한 승인
 *       → 웹 앱 URL 뒤에 ?key=<KEY> 를 붙여 GitHub 시크릿 EPILOGUE_SHEET_WEBHOOK 에 저장
 *
 * 봇이 보내는 값: {"label": "12/12(토)", "names": ["표웅식", ...], "mode": "replace"(선택)}
 * 동작: '출석' 탭 2행의 다음 빈 회차 칸에 label을 적고, A열 이름이 같은 사람을 TRUE로 체크,
 *       '설정'!B3(진행한 회차 수)를 1 올림. 같은 label이 이미 있으면 아무것도 바꾸지 않음.
 *       mode가 "replace"면(디스코드 [✅ 이 멤버로 확정]) 같은 label 회차가 있을 때 그 열의 체크를 모두 풀고
 *       이 명단으로 다시 체크함 (회차 수는 그대로). 없으면 새 회차로 만듦.
 * 고친 뒤: 배포 → 배포 관리 → 연필(수정) → 버전 '새 버전' → 배포. (새 배포를 만들면 주소가 바뀌니 하지 말 것)
 */
const KEY = 'CHANGE_ME';
const SHEET = '출석';
const SETTINGS = '설정';
const FIRST_COL = 7;   // G열 = 1회차
const FIRST_ROW = 3;   // 3행부터 사람

function doPost(e) {
  if (!e || !e.parameter || e.parameter.key !== KEY || KEY === 'CHANGE_ME') {
    return out_({status: 'error', error: 'key'});
  }
  const lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    return out_(apply_(JSON.parse(e.postData.contents)));
  } catch (err) {
    return out_({status: 'error', error: String(err)});
  } finally {
    lock.releaseLock();
  }
}

function apply_(body) {
  const label = String(body.label || '').trim();
  const names = (body.names || []).map(function (n) { return String(n).trim(); }).filter(String);
  if (!label) return {status: 'error', error: 'label 없음'};
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sh = ss.getSheetByName(SHEET);
  const conf = ss.getSheetByName(SETTINGS);
  const lastCol = sh.getMaxColumns();
  const header = sh.getRange(2, FIRST_COL, 1, lastCol - FIRST_COL + 1).getDisplayValues()[0];
  const norm = function (s) { return String(s).replace(/\s/g, '').toLowerCase(); };
  const lastRow = sh.getLastRow();
  let col = 0, round = 0, replaced = false;
  for (let i = 0; i < header.length; i++) {
    if (norm(header[i]) !== norm(label)) continue;
    if (body.mode !== 'replace') return {status: 'exists', round: i + 1};
    col = FIRST_COL + i; round = i + 1; replaced = true;
    if (lastRow >= FIRST_ROW) {  // 그 회차 체크를 모두 풀고 아래에서 명단대로 다시 체크
      const rng = sh.getRange(FIRST_ROW, col, lastRow - FIRST_ROW + 1, 1);
      rng.setValues(rng.getValues().map(function (r) { return [r[0] === true ? false : r[0]]; }));
    }
    break;
  }
  const done = Number(conf.getRange('B3').getValue()) || 0;
  if (!replaced) {
    col = FIRST_COL + done; round = done + 1;
    if (col > lastCol) return {status: 'error', error: '회차 칸이 모자람'};
    if (String(header[done]).trim() !== '') {
      return {status: 'error', error: (done + 1) + '회차 칸(2행)이 비어 있지 않음: 설정 B3 확인 필요'};
    }
  }
  const people = lastRow >= FIRST_ROW
    ? sh.getRange(FIRST_ROW, 1, lastRow - FIRST_ROW + 1, 1).getDisplayValues().map(function (r) { return r[0]; })
    : [];
  const rowOf = {};
  people.forEach(function (n, i) { if (String(n).trim()) rowOf[norm(n)] = FIRST_ROW + i; });
  const matched = [], unmatched = [];
  names.forEach(function (n) {
    const r = rowOf[norm(n)];
    if (r) {
      if (matched.indexOf(n) < 0) { sh.getRange(r, col).setValue(true); matched.push(n); }
    } else if (unmatched.indexOf(n) < 0) {
      unmatched.push(n);
    }
  });
  if (!replaced) {
    sh.getRange(2, col).setValue(label);
    conf.getRange('B3').setValue(done + 1);
  }
  return {status: 'ok', round: round, replaced: replaced, matched: matched, unmatched: unmatched};
}

function out_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}
