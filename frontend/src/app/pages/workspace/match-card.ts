import { Component, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { Api, ApiError } from '../../api';
import { ApplicationMatch, MatchGap } from '../../models';

/** The bullet being worked on for one gap. suggestedOwner: where the AI placed it, to notice when you move it. */
interface GapEdit { owner: string; suggestedOwner: string; text: string; note: string; busy: '' | 'draft' | 'save'; error: string; }

/** The ATS match: the score, the tools that go on the résumé by themselves, and the gaps, opened one at a time. */
@Component({
  selector: 'app-match-card',
  imports: [FormsModule, RouterLink],
  template: `
    <div class="card" data-testid="match-card">
      @if (needsProfile()) {
        <p><a routerLink="/profile">Set up your profile</a> to see how your experience matches this job.</p>
      } @else if (error()) {
        <div class="msg bad" role="alert">{{ error() }}</div>
        <button class="secondary tight" type="button" (click)="load(applicationId())">Try again</button>
      } @else if (!match()) {
        <p class="muted"><span class="spinner"></span> Comparing the posting with your experience…</p>
      }
      @if (match(); as m) {
        @if (m.score === null) {
          <p class="muted" style="margin:0">This posting lists no technical skills to compare, so there is no ATS match score.</p>
        } @else {
          <div class="head">
            <b class="score" data-testid="ats-score">{{ m.score }}%</b>
            <div>
              <h3>{{ m.resume_version ? 'ATS match' : 'Expected ATS match' }}</h3>
              <span class="small muted">{{ m.resume_version ? 'Measured on résumé v' + m.resume_version
                : 'What your résumé will cover once you create it' }}. Employers set their own screening rules.</span>
            </div>
          </div>
          @if (m.waiting.length) {
            <div class="msg info" data-testid="waiting">
              {{ names(m.waiting) }} {{ m.waiting.length === 1 ? 'is' : 'are' }} backed by your experience but not on this version.
              <button class="primary tight" type="button" [disabled]="working()" (click)="update.emit()">
                Update résumé to {{ m.after_update }}%</button>
            </div>
          }
          @if (m.added.length) {
            <details data-testid="added-tools">
              <summary><b>✓ {{ m.added.length }} {{ m.resume_version ? 'on your résumé' : 'added automatically' }}</b>
                <span class="small muted"> {{ names(m.added) }}</span></summary>
              @for (tool of m.added; track tool.keyword) {
                <p class="small"><b>{{ tool.keyword }}</b>
                  @if (tool.owner) { <span class="muted"> · {{ tool.owner }}</span> }
                  @if (tool.text) { <br>{{ tool.text }} }</p>
              }
            </details>
          }
          @if (open().length) {
            <div data-testid="match-gaps">
              <b>{{ open().length }} {{ open().length === 1 ? 'gap' : 'gaps' }}</b>
              <span class="small muted"> · select one to see a suggested bullet</span>
              <div class="gaps">
                @for (gap of open(); track gap.suggestion_id) {
                  <button type="button" class="chip bad" [attr.aria-expanded]="current()?.suggestion_id === gap.suggestion_id"
                          (click)="toggle(gap)">{{ gap.keyword }}{{ gap.required ? '' : ' (preferred)' }}</button>
                }
              </div>
            </div>
          } @else if (!m.waiting.length) {
            <p class="good small">✓ No open gaps.</p>
          }
          @if (current(); as gap) {
            @if (edits()[gap.suggestion_id]; as edit) {
              <div class="panel" data-testid="gap-editor">
                <b>{{ gap.keyword }}</b>
                @if (gap.source && gap.source !== gap.keyword) { <div class="small muted">Posting: {{ gap.source }}</div> }
                @if (gap.listed_only) { <div class="small muted">It is in your skills list, but no bullet shows it.</div> }
                @if (edit.busy === 'draft') {
                  <p class="muted" role="status"><span class="spinner"></span> Writing a suggestion…</p>
                } @else {
                  <label>Employer or project
                    <select [ngModel]="edit.owner" (ngModelChange)="patch(gap, { owner: $event })">
                      @for (owner of owners(); track owner) { <option [value]="owner">{{ owner }}</option> }
                    </select></label>
                  <label>Suggested bullet
                    <textarea rows="3" [ngModel]="edit.text" (ngModelChange)="patch(gap, { text: $event })"
                              [placeholder]="'What you did with ' + gap.keyword"></textarea></label>
                  @if (edit.note) { <p class="small muted">Why here: {{ edit.note }}</p> }
                  <p class="small muted">This is only a suggestion. Add it if you really did this work; change anything that isn't right.</p>
                }
                @if (edit.error) { <p class="small warn-text" role="alert">{{ edit.error }}</p> }
                <div class="actions">
                  <button class="primary tight" type="button" [disabled]="!!edit.busy || !edit.text.trim() || !edit.owner" (click)="add(gap)">
                    {{ edit.busy === 'save' ? 'Adding…' : 'I did this, add it' }}</button>
                  <button class="secondary tight" type="button" [disabled]="!!edit.busy" (click)="suggest(gap, true)">
                    {{ edit.text ? 'Suggest another' : 'Suggest a bullet' }}</button>
                  <button class="secondary tight" type="button" [disabled]="!!edit.busy" (click)="reject(gap)">Not my experience</button>
                </div>
              </div>
            }
          }
          @if (rejected().length) {
            <p class="small muted" data-testid="rejected-gaps">Not your experience:
              @for (gap of rejected(); track gap.suggestion_id) {
                {{ gap.keyword }} <button class="link-btn small" type="button" [attr.aria-label]="'Undo ' + gap.keyword"
                                          (click)="undo(gap)">Undo</button>&nbsp;
              }</p>
          }
        }
        @if (done()) { <p class="small good" role="status">{{ done() }}</p> }
      }
    </div>
  `,
  styles: [`.head { display: flex; gap: 14px; align-items: center; } .head h3 { margin: 0; }
    .score { font-size: 34px; line-height: 1; } details { margin: 12px 0; } details p { margin: 8px 0; }
    .gaps { margin-top: 6px; } .gaps .chip { border: 1px solid transparent; cursor: pointer; font: inherit; font-size: 13px; padding: 5px 12px; }
    .gaps .chip[aria-expanded=true] { border-color: var(--bad); }`],
})
export class MatchCard {
  private readonly api = inject(Api);

  readonly applicationId = input.required<number>();
  /** Changes when the score has to be read again (a new résumé version, an edited posting). */
  readonly refresh = input<unknown>(null);
  readonly working = input(false);
  readonly update = output<void>();

  protected readonly match = signal<ApplicationMatch | null>(null);
  protected readonly error = signal('');
  protected readonly needsProfile = signal(false);
  protected readonly owners = signal<string[]>([]);
  protected readonly edits = signal<Record<number, GapEdit>>({});
  protected readonly done = signal('');
  private readonly openId = signal<number | null>(null);

  protected readonly open = computed(() => (this.match()?.gaps ?? []).filter(gap => !gap.dismissed));
  protected readonly rejected = computed(() => (this.match()?.gaps ?? []).filter(gap => gap.dismissed));
  protected readonly current = computed(() => this.open().find(gap => gap.suggestion_id === this.openId()) ?? null);

  constructor() {
    let shown: number | null = null;
    effect(() => {
      const id = this.applicationId();
      this.refresh();
      untracked(() => {
        if (id !== shown) { this.match.set(null); this.edits.set({}); this.openId.set(null); }
        shown = id;
        this.done.set('');
        void this.load(id);
      });
    });
  }

  protected names(tools: { keyword: string }[]) { return tools.map(tool => tool.keyword).join(', '); }

  protected async load(id: number) {
    try {
      const match = await this.api.applicationMatch(id);
      if (id !== this.applicationId()) return;
      this.match.set(match);
      this.error.set('');
      this.needsProfile.set(false);
    } catch (e) {
      if (id !== this.applicationId()) return;
      const err = e as ApiError;
      this.needsProfile.set(err.status === 404 && /profile/i.test(err.message));
      this.error.set(err.message);
    }
  }

  protected patch(gap: MatchGap, change: Partial<GapEdit>) {
    this.edits.update(all => ({ ...all, [gap.suggestion_id]: { ...all[gap.suggestion_id], ...change } }));
  }

  protected async toggle(gap: MatchGap) {
    this.done.set('');
    if (this.openId() === gap.suggestion_id) { this.openId.set(null); return; }
    this.openId.set(gap.suggestion_id);
    if (this.edits()[gap.suggestion_id]) return;                 // keep what you typed
    this.patch(gap, { owner: gap.owner ?? '', suggestedOwner: gap.owner ?? '', text: gap.text ?? '', note: gap.note ?? '',
      busy: gap.text ? '' : 'draft', error: '' });
    if (!this.owners().length) {
      try {
        const p: any = await this.api.profile();
        this.owners.set([...(p.experience ?? []).map((e: any) => e.company), ...(p.projects ?? []).map((x: any) => x.name)]);
      } catch (e) { this.patch(gap, { error: (e as ApiError).message }); }
    }
    if (!gap.text) await this.suggest(gap);
  }

  /** again: a different task than the last one, at the employer you picked if you changed it. */
  protected async suggest(gap: MatchGap, again = false) {
    const edit = this.edits()[gap.suggestion_id];
    const moved = edit.owner && edit.owner !== edit.suggestedOwner ? edit.owner : undefined;
    this.patch(gap, { busy: 'draft', error: '' });
    try {
      const draft = await this.api.draftGap(gap.suggestion_id, again, moved);
      if (draft.already_covered) { await this.load(this.applicationId()); this.patch(gap, { busy: '' }); return; }
      this.patch(gap, { busy: '', owner: draft.draft_owner ?? '', suggestedOwner: draft.draft_owner ?? '',
        text: draft.draft_text ?? '', note: draft.draft_note ?? '' });
    } catch (e) {
      this.patch(gap, { busy: '', owner: edit.owner || this.owners()[0] || '', error: (e as ApiError).message });
    }
  }

  protected async add(gap: MatchGap) {
    const edit = this.edits()[gap.suggestion_id];
    this.patch(gap, { busy: 'save', error: '' });
    try {
      await this.api.confirmGap(gap.suggestion_id, edit.owner, edit.text.trim());
      await this.load(this.applicationId());
      this.forget(gap);
      this.done.set(`${gap.keyword} added at ${edit.owner}.`);
    } catch (e) {
      this.patch(gap, { busy: '', error: (e as ApiError).message });
    }
  }

  protected async reject(gap: MatchGap) {
    try {
      for (const id of gap.option_ids) await this.api.dismissGap(id).catch((e: ApiError) => { if (e.status !== 404) throw e; });
      await this.load(this.applicationId());
      this.forget(gap);
    } catch (e) { this.patch(gap, { error: (e as ApiError).message }); }
  }

  protected async undo(gap: MatchGap) {
    try {
      for (const id of gap.option_ids) await this.api.reopenGap(id).catch((e: ApiError) => { if (e.status !== 404) throw e; });
      await this.load(this.applicationId());
    } catch (e) { this.error.set((e as ApiError).message); }
  }

  private forget(gap: MatchGap) {
    this.edits.update(({ [gap.suggestion_id]: _, ...rest }) => rest);
    this.openId.set(null);
  }
}
