import { Component, computed, DestroyRef, effect, inject, input, output, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { Api, ApiError } from '../api';
import { GapSuggestion, VerifiedGapEvidence } from '../models';

/** What you are about to add for one gap: the AI's line (or your own), where it happened, and your confirmation. */
type GapEdit = { owner: string; text: string; confirmed: boolean; suggested?: boolean };
interface GapForm extends GapEdit { drafting: boolean; failed: string; validation: string; showDirect: boolean; }

@Component({
  selector: 'app-gap-review-panel',
  imports: [FormsModule, RouterLink],
  template: `
    @if (jobId() || opened()) {
      <div class="panel" data-testid="gap-review">
        <h3>Experience Bank suggestions</h3>
        @if (suggestions().length || verified().length) {
          <p class="small muted">Suggest a bullet uses your saved experience to draft a complete line and pick an employer or project.
            Accept a bullet only if you did the work, or select several to update the résumé together.</p>
        }
        @if (loading()) { <p class="muted">Loading suggestions…</p> }
        @if (verified().length) {
          <h4>Verified bullets available</h4>
          @for (r of verified(); track r.keyword) {
            @if (r.options[0]; as option) {
              <div class="card">
                <b>{{ r.keyword }}</b> <span class="small muted">· {{ option.owner }}</span>
                <p>{{ option.text }}</p>
                <label class="small"><input type="checkbox" role="switch" [checked]="selectedVerified().includes(option.record_id)"
                    [disabled]="saving()" (change)="toggleVerified(option.record_id)"> Include verified {{ r.keyword }} bullet in next résumé</label>
                <button type="button" class="secondary" [disabled]="saving()" (click)="approveAll(option.record_id)">
                  Use saved {{ r.keyword }} bullet and update résumé
                </button>
              </div>
            }
          }
        }
        @for (r of suggestions(); track r.id) {
          <div class="card" [attr.data-testid]="'gap-row-' + r.id">
            <b>{{ r.skill }}</b> <span class="small muted">· {{ r.job_title }} at {{ r.job_company }}</span>
            <p class="small muted">The posting asks for: {{ r.requirement }}</p>
            @if (forms()[r.id]; as f) {
              @if (f.drafting) {
                <p class="small muted" data-testid="gap-drafting">Writing a suggested bullet…</p>
              }
              @if (f.failed && !f.validation) { <p class="small warn-text" role="status">{{ f.failed }}</p> }
              @if (r.record_id) {
                <p class="small"><a routerLink="/profile">Experience Bank</a> · {{ r.record_id }} · Awaiting your review</p>
              }
              @if (r.draft_is_related) {
                <p class="small"><b>Related experience · {{ r.draft_owner }}</b></p>
                <p data-testid="related-gap-draft">{{ r.draft_text }}</p>
                @if (r.review_text) {
                  <p><b>Proposed bullet for review</b></p>
                  <p data-testid="proposed-gap-draft">{{ r.review_text }}</p>
                  <p class="hint">Confirm this example only if it describes work you did.</p>
                }
                @if (r.draft_note) { <p class="small muted">{{ r.draft_note }}</p> }
                <div class="actions">
                  @if (r.review_text && !f.showDirect) {
                    <button type="button" class="primary" [disabled]="saving() || f.drafting"
                            (click)="acceptDraft(r, r.draft_owner, proposalText(r))">Accept bullet and update résumé</button>
                  }
                  @if (r.draft_text) {
                    <button type="button" class="primary" [disabled]="saving() || f.drafting"
                            (click)="acceptDraft(r, r.draft_owner, r.draft_text, true)">{{ r.draft_reused_id ? 'Use saved bullet and update résumé' : 'Use related bullet and update résumé' }}</button>
                  }
                  <button type="button" class="secondary" [disabled]="saving() || f.drafting || f.confirmed"
                          (click)="write(r, true, r.draft_owner ?? undefined)">{{ r.review_text ? 'Rewrite bullet' : 'Suggest a bullet' }}</button>
                  <button type="button" class="link-btn" (click)="toggleDirect(r)">
                    {{ f.showDirect ? 'Hide direct experience' : r.review_text ? 'Review proposed bullet' : 'Add direct experience' }}</button>
                  <button type="button" class="link-btn" [disabled]="saving()" (click)="dismiss(r)">Dismiss</button>
                </div>
              }
              @if (!r.draft_is_related || f.showDirect) {
              <label>Employer or project
                <select [ngModel]="f.owner" (ngModelChange)="edit(r.id, { owner: $event })" [disabled]="saving()">
                  <option value="">Choose where you used it</option>
                  @for (name of owners(); track name) { <option [value]="name">{{ name }}</option> }
                </select>
              </label>
              <label>{{ f.text ? 'Bullet for ' + r.skill : 'Your bullet (optional)' }}
                <textarea rows="3" maxlength="600" [ngModel]="f.text" (ngModelChange)="edit(r.id, { text: $event })"
                          [disabled]="saving()" [attr.aria-invalid]="f.validation ? 'true' : null"></textarea>
              </label>
              @if (f.validation) { <p class="small warn-text" role="alert">{{ f.validation }}</p> }
              @if (!r.draft_is_related && r.draft_note && (r.draft_owner ?? '') === f.owner && r.draft_text === f.text) {
                <p class="small muted">Why here: {{ r.draft_note }}</p>
              }
              <label class="small"><input type="checkbox" role="switch" [ngModel]="f.confirmed" (ngModelChange)="markConfirmed(r.id, $event)"
                  [disabled]="saving() || !canConfirm(f)"> I did this work. Include this bullet in the next résumé.</label>
              @if (canConfirm(f) && (r.draft_text === f.text || proposalText(r) === f.text)) {
                <button type="button" class="primary" [disabled]="saving() || f.drafting"
                        (click)="acceptDraft(r, f.owner, f.text)">Accept bullet and update résumé</button>
              }
              @if (!r.draft_is_related) { <div class="actions">
                <button type="button" class="secondary" [disabled]="saving() || f.drafting || f.confirmed" (click)="write(r, true, f.owner)">
                  {{ r.draft_text && r.draft_owner === f.owner ? 'Rewrite bullet' : 'Suggest a bullet' }}</button>
                <button type="button" class="link-btn" [disabled]="saving()" (click)="dismiss(r)">Dismiss</button>
              </div> }
              }
            }
          </div>
        } @empty {
          @if (!loading() && !verified().length) { <p class="small muted">No pending technical suggestions.</p> }
        }
        @if (suggestions().length || verified().length) {
          <div class="actions" data-testid="gap-add-all">
            <button type="button" class="primary" [disabled]="saving() || !selectedCount()" (click)="approveAll()">{{ addLabel() }}</button>
          </div>
        }
        @if (message()) { <p role="status" data-testid="gap-result">{{ message() }}</p> }
        @if (latestApp()) {
          <a [routerLink]="['/applications', latestApp()]">Open application and check resume progress</a>
        }
      </div>
    } @else {
      <button type="button" class="secondary" (click)="open()">Review job-related technical gaps</button>
    }
  `,
})
export class GapReviewPanel {
  private api = inject(Api);
  private destroyRef = inject(DestroyRef);
  private draftKey?: string;
  private loadVersion = 0;
  readonly jobId = input<number>();
  readonly requirementsKey = input('');
  readonly changed = output<void>();
  protected readonly opened = signal(false);
  protected readonly suggestions = signal<GapSuggestion[]>([]);
  protected readonly verified = signal<VerifiedGapEvidence[]>([]);
  protected readonly selectedVerified = signal<string[]>([]);
  protected readonly owners = signal<string[]>([]);
  protected readonly latestApp = signal<number | null>(null);
  protected readonly saving = signal(false);
  protected readonly loading = signal(false);
  protected readonly message = signal('');
  protected readonly forms = signal<Record<number, GapForm>>({});

  constructor() {
    effect(() => {
      const jobId = this.jobId();
      const requirements = this.requirementsKey();
      if (jobId) untracked(() => this.load(jobId, requirements));
    });
  }

  protected open() {
    this.opened.set(true);
    void this.load();
  }

  private async load(jobId?: number, requirements = '') {
    const version = ++this.loadVersion;
    const current = () => !this.destroyRef.destroyed && this.loadVersion === version && this.requirementsKey() === requirements;
    this.loading.set(true);
    try {
      const [rows, account, verified] = await Promise.all([this.api.experienceGaps(jobId), this.api.me().catch(() => null),
        jobId ? this.api.verifiedGapEvidence(jobId).catch(() => []) : []]);
      if (!current() || this.jobId() !== jobId) return;
      this.draftKey = account ? `job-agent.gap-edits.${account.username ?? 'local'}` : undefined;
      const edits = this.savedEdits();
      const kept = this.forms();
      const previous = new Map(this.suggestions().map(row => [row.id, row]));
      const refreshed: GapSuggestion[] = [];
      this.forms.set(Object.fromEntries(rows.map(row => {
        const saved = kept[row.id] ?? edits[row.id];
        if (saved && this.wasReplaced(row, saved, previous.get(row.id))) {
          refreshed.push(row);
          return [row.id, this.formFor(row)];
        }
        return [row.id, kept[row.id] ?? this.formFor(row, edits[row.id])];
      })));
      if (refreshed.length) {
        this.storeEdits(undefined, refreshed.map(row => row.id));
        this.message.set(`Updated ${refreshed.map(row => row.skill).join(', ')}. Review the new wording before selecting those bullets.`);
      }
      this.suggestions.set(rows);
      this.verified.set(verified);
      this.restoreVerified(verified);
      if (rows.length) await this.loadOwners();
    } catch (e) { if (current()) this.message.set((e as ApiError).message); return; }
    finally { if (current()) this.loading.set(false); }
    // Reuse cached drafts and let the user edit any row while the remaining drafts are written.
    for (const r of this.suggestions()) {
      if (!current() || this.jobId() !== jobId) break;
      const form = this.forms()[r.id];
      if (!r.draft_text && !form?.text) await this.write(r, false, form?.owner);
    }
  }

  private isSuggestion(row: GapSuggestion | undefined, edit: GapEdit) {
    const text = edit.text.trim();
    return !!row && !!text && row.draft_owner === edit.owner &&
      (this.proposalText(row).trim() === text || (!row.draft_is_related && row.draft_text?.trim() === text));
  }

  private wasReplaced(row: GapSuggestion, edit: GapEdit, previous?: GapSuggestion) {
    const retired = row.superseded_texts?.some(text =>
      text.replace(/^\s*if confirmed:\s*/i, '').trim() === edit.text.trim());
    return retired || ((edit.suggested || this.isSuggestion(previous, edit)) && !this.isSuggestion(row, edit));
  }

  private formFor(r: GapSuggestion, edit?: GapEdit): GapForm {
    return { owner: r.draft_is_related ? '' : r.draft_owner ?? '', text: r.draft_is_related ? '' : r.draft_text ?? '',
      confirmed: false, ...edit, drafting: false, failed: '', validation: '', showDirect: !!edit?.text };
  }

  private savedEdits(): Record<number, GapEdit> {
    if (!this.draftKey) return {};
    try { return JSON.parse(sessionStorage.getItem(this.draftKey) ?? '{}'); }
    catch { return {}; }
  }

  private storeEdits(save?: number, remove: number[] = []) {
    if (!this.draftKey) return;
    const edits = this.savedEdits();
    if (save !== undefined && this.forms()[save]) {
      const { owner, text, confirmed } = this.forms()[save];
      const edit = { owner, text, confirmed };
      edits[save] = { ...edit, suggested: this.isSuggestion(this.suggestions().find(row => row.id === save), edit) };
    }
    for (const id of remove) delete edits[id];
    try { sessionStorage.setItem(this.draftKey, JSON.stringify(edits)); } catch { /* storage unavailable */ }
  }

  private async loadOwners() {
    if (this.owners().length) return;
    const p = await this.api.profile() as { experience?: { company: string }[]; projects?: { name: string }[] };
    this.owners.set([...new Set([...(p.experience ?? []).map(x => x.company), ...(p.projects ?? []).map(x => x.name)])]);
  }

  /** Change one gap's form (a new object, so the screen redraws). */
  private patch(id: number, changes: Partial<GapForm>) {
    this.forms.update(all => all[id] ? { ...all, [id]: { ...all[id], ...changes } } : all);
  }

  protected async write(r: GapSuggestion, again: boolean, owner?: string) {
    const original = this.forms()[r.id];
    if (!original || original.drafting || original.confirmed || !this.suggestions().some(row => row.id === r.id)) return;
    this.patch(r.id, { drafting: true, failed: '' });
    const started = this.forms()[r.id];
    try {
      const d = await this.api.draftGap(r.id, again, owner);
      if (d.already_covered) {
        this.refreshClosedGap(r.id);
        return;
      }
      const updated = { ...r, ...d, review_text: d.review_text ?? (d.record_id && d.record_id === r.record_id ? r.review_text : null) };
      this.suggestions.update(rows => rows.map(x => x.id === r.id ? updated : x));
      if (this.forms()[r.id] === started) {
        const refreshed = original.text === this.proposalText(r) ? this.proposalText(updated) : '';
        this.patch(r.id, { drafting: false, owner: d.draft_is_related ? original.owner : d.draft_owner ?? original.owner,
          text: d.draft_is_related ? refreshed || original.text : d.draft_text ?? original.text, validation: '' });
        if (this.savedEdits()[r.id]) this.storeEdits(r.id);
      } else {
        this.patch(r.id, { drafting: false });
      }
    } catch (e) {
      if ((e as ApiError).status === 404) this.refreshClosedGap(r.id);
      else this.patch(r.id, { drafting: false, failed: (e as ApiError).message });
    }
  }

  private refreshClosedGap(id: number) {
    this.storeEdits(undefined, [id]);
    this.suggestions.update(rows => rows.filter(row => row.id !== id));
    this.changed.emit();
    void this.load(this.jobId(), this.requirementsKey());
  }

  protected toggleDirect(row: GapSuggestion) {
    const f = this.forms()[row.id];
    if (!f) return;
    const proposed = this.proposalText(row);
    const text = f.text || (!f.showDirect && (!f.owner || f.owner === row.draft_owner) ? proposed : '');
    this.patch(row.id, { showDirect: !f.showDirect, owner: f.owner || row.draft_owner || '', text });
  }

  protected proposalText(row?: GapSuggestion) {
    return row?.review_text?.replace(/^\s*if confirmed:\s*/i, '') ?? '';
  }

  protected async acceptDraft(row: GapSuggestion, owner: string | null | undefined, text: string, related = false) {
    if (!owner || !this.canConfirm({ owner, text })) return;
    this.saving.set(true);
    this.message.set('');
    try {
      const result = await this.api.confirmGap(row.id, owner, text.trim(), related);
      this.message.set(`Saved ${result.record_id} to your Experience Bank. A new résumé has been requested.`);
      this.latestApp.set(result.application_id);
      if (!related) {
        this.storeEdits(undefined, [row.id]);
        this.suggestions.update(rows => rows.filter(x => x.id !== row.id));
      }
      this.changed.emit();
    } catch (error) {
      if ((error as ApiError).status === 404) this.refreshClosedGap(row.id);
      else this.message.set((error as ApiError).message);
    } finally { this.saving.set(false); }
  }

  private verifiedKey() { return this.draftKey ? `${this.draftKey}.verified.${this.jobId()}` : undefined; }

  private restoreVerified(rows: VerifiedGapEvidence[]) {
    const key = this.verifiedKey();
    if (!key) { this.selectedVerified.set([]); return; }
    try {
      const available = new Set(rows.flatMap(row => row.options.map(option => option.record_id)));
      const ids: string[] = JSON.parse(sessionStorage.getItem(key) ?? '[]');
      this.selectedVerified.set(ids.filter(id => available.has(id)));
    } catch { this.selectedVerified.set([]); }
  }

  private saveVerified() {
    const key = this.verifiedKey();
    try { if (key) sessionStorage.setItem(key, JSON.stringify(this.selectedVerified())); } catch { /* storage unavailable */ }
  }

  protected toggleVerified(id: string) {
    this.selectedVerified.update(ids => ids.includes(id) ? ids.filter(selected => selected !== id) : [...ids, id]);
    this.saveVerified();
  }

  protected edit(id: number, changes: Partial<Pick<GapForm, 'owner' | 'text'>>) {
    const original = this.suggestions().find(row => row.id === id);
    const text = this.forms()[id]?.text;
    const proposed = this.proposalText(original);
    if (changes.owner !== undefined && original?.draft_owner !== changes.owner &&
        (original?.draft_text === text || proposed === text)) {
      changes = { ...changes, text: '' };
    }
    this.patch(id, { ...changes, confirmed: false, validation: '' });
    this.storeEdits(id);
  }

  protected markConfirmed(id: number, confirmed: boolean) {
    this.patch(id, { confirmed });
    this.storeEdits(id);
  }

  protected canConfirm(form: Pick<GapForm, 'owner' | 'text'>) {
    return !!form.owner && form.text.trim().length >= 10 &&
      !/[\[\]{}]|<[^>]+>|^\s*if confirmed:|\b(?:TODO|TBD|insert here|if you used|describe how|example if true|draft only if true)\b/i.test(form.text);
  }

  /** The lines you ticked as true (only those still on the list). */
  protected readonly ready = computed(() => {
    const forms = this.forms();
    return this.suggestions().filter(r => forms[r.id]?.confirmed);
  });
  protected readonly selectedCount = computed(() => this.ready().length + this.selectedVerified().length);
  protected readonly addLabel = computed(() => {
    const n = this.selectedCount();
    return n ? `Generate résumé with ${n} selected bullet${n > 1 ? 's' : ''}` : 'Select bullets for the next résumé';
  });

  protected async approveAll(verifiedId?: string) {
    const rows = verifiedId ? [] : this.ready();
    const verified = verifiedId ? [verifiedId] : this.selectedVerified();
    this.saving.set(true);
    this.message.set('');
    try {
      const items = rows.map(r => ({ id: r.id, owner: this.forms()[r.id].owner, text: this.forms()[r.id].text.trim() }));
      const result = await this.api.confirmGaps(items, this.jobId(), verified);
      const rejected = result.rejected ?? {};
      const done = new Set(result.record_ids.length ? rows.filter(r => !(r.id in rejected)).map(r => r.id) : []);
      for (const r of rows) {
        if (rejected[r.id]) this.patch(r.id, { validation: rejected[r.id] });
      }
      const saved = result.record_ids.length ? `${result.record_ids.length} ${result.record_ids.length === 1 ? 'line' : 'lines'} verified. A new résumé has been requested.` : '';
      const issues = rows.filter(r => r.id in rejected).map(r => r.skill);
      const needsWork = issues.length ? `Review ${issues.join(', ')} above, then save your selected bullets together.` : '';
      this.message.set([saved, needsWork].filter(Boolean).join(' '));
      if (result.application_ids.length) this.latestApp.set(result.application_ids[0]);
      this.storeEdits(undefined, [...done]);
      this.suggestions.update(list => list.filter(x => !done.has(x.id)));
      if (issues.length) void this.load(this.jobId(), this.requirementsKey());
      if (result.record_ids.length) {
        this.verified.update(list => list.filter(row => !row.options.some(option => verified.includes(option.record_id))));
        this.selectedVerified.update(ids => ids.filter(id => !verified.includes(id)));
        this.saveVerified();
        this.changed.emit();
      }
    } catch (e) { this.message.set((e as ApiError).message); }
    finally { this.saving.set(false); }
  }

  protected async dismiss(row: GapSuggestion) {
    this.saving.set(true);
    try {
      await this.api.dismissGap(row.id);
      this.storeEdits(undefined, [row.id]);
      this.suggestions.update(rows => rows.filter(x => x.id !== row.id));
    } catch (e) { this.message.set((e as ApiError).message); }
    finally { this.saving.set(false); }
  }
}
