import { TestBed } from '@angular/core/testing';

import { button, settle, setup, text } from '../../testing/setup';
import { MatchCard } from './match-card';

const GAP = { keyword: 'Snowflake', required: true, source: 'Snowflake', suggestion_id: 4, skill: 'Snowflake', option_ids: [4],
  dismissed: false, listed_only: false, owner: null, text: null, note: null };
const MATCH = { job_id: 1, score: 66.7, after_update: 66.7, resume_version: null, waiting: [],
  added: [{ keyword: 'Cypress', required: true, owner: 'Example Corp (fictional)', text: 'Built Cypress tests (fictional).' }], gaps: [GAP] };
const PROFILE = { experience: [{ company: 'Example Corp (fictional)' }, { company: 'Second Co (fictional)' }], projects: [] };

async function card(match: object = MATCH) {
  const ctx = setup([MatchCard]);
  const fixture = TestBed.createComponent(MatchCard);
  fixture.componentRef.setInput('applicationId', 7);
  fixture.detectChanges();
  ctx.http.expectOne('/applications/7/match').flush(match);
  await settle(fixture);
  return { ...ctx, fixture };
}

describe('MatchCard', () => {
  it('shows the score, what goes in by itself and the gaps without asking the AI', async () => {
    const { fixture, http } = await card();
    expect(text(fixture)).toContain('66.7%');
    expect(text(fixture)).toContain('Expected ATS match');
    expect(text(fixture)).toContain('1 added automatically');
    http.verify();
  });

  it('writes a suggestion only when a gap is opened, and adds it without generating', async () => {
    const { fixture, http } = await card();
    button(fixture, 'Snowflake').click();
    await settle(fixture);
    http.expectOne('/profile').flush(PROFILE);
    await settle(fixture);
    http.expectOne(r => r.url === '/experience-gaps/4/draft').flush({ draft_owner: 'Example Corp (fictional)',
      draft_text: 'Validated Snowflake loads (fictional).', draft_note: 'Data checks happened there.' });
    await settle(fixture);
    expect(text(fixture)).toContain('Why here: Data checks happened there.');
    button(fixture, 'I did this, add it').click();
    const save = http.expectOne('/experience-gaps/4/confirm');
    expect(save.request.body).toEqual({ owner: 'Example Corp (fictional)', text: 'Validated Snowflake loads (fictional).',
      confirmed: true, generate: false });
    save.flush({ record_id: 'GAP1', application_id: 7 });
    await settle(fixture);
    http.expectOne('/applications/7/match').flush({ ...MATCH, score: 100, gaps: [] });
    await settle(fixture);
    expect(text(fixture)).toContain('100%');
    expect(text(fixture)).toContain('No open gaps');
    http.verify();
  });

  it('keeps the text and says what went wrong when a suggestion fails', async () => {
    const { fixture, http } = await card({ ...MATCH, gaps: [{ ...GAP, owner: 'Second Co (fictional)', text: 'Kept line (fictional).' }] });
    button(fixture, 'Snowflake').click();
    await settle(fixture);
    http.expectOne('/profile').flush(PROFILE);
    await settle(fixture);
    button(fixture, 'Suggest another').click();
    http.expectOne(r => r.url === '/experience-gaps/4/draft').flush({ detail: 'Try again.' }, { status: 502, statusText: 'Bad' });
    await settle(fixture);
    expect(text(fixture)).toContain('Try again.');
    expect((fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement).value).toBe('Kept line (fictional).');
  });

  it('offers the update when backed tools are not on the latest version', async () => {
    const { fixture } = await card({ ...MATCH, resume_version: 1, after_update: 100, waiting: [{ ...MATCH.added[0], keyword: 'Snowflake' }], gaps: [] });
    const updated = vi.fn();
    fixture.componentInstance.update.subscribe(updated);
    button(fixture, 'Update résumé to 100%').click();
    expect(updated).toHaveBeenCalledOnce();
  });
});
