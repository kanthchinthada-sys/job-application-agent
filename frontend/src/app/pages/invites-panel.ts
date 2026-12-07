import { Component, inject, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { copyText } from '../clipboard';

import { Api, ApiError } from '../api';
import { Invite } from '../models';
import { Msg, MsgBox } from '../ui';

/** Invite friends (admin only, on a copy where sign-up needs an invite): one-time codes, each shown once. */
@Component({
  selector: 'app-invites-panel',
  imports: [FormsModule, MsgBox],
  template: `
    <div class="card" data-testid="invites">
      <h2>Invite friends</h2>
      <p class="hint">Each invite works once. Send your friend the link: they open it on their phone, create their own
        account, and get their own private workspace. They add their own Claude or OpenAI key under Profile, so their
        résumés are billed to them.</p>
      <div class="row">
        <input class="wide" aria-label="Who is it for" [(ngModel)]="note" placeholder="Who is it for (only you see this)">
        <button class="primary tight" type="button" [disabled]="busy()" (click)="create()">Create invite</button>
      </div>
      @if (made(); as m) {
        <div class="msg ok" data-testid="invite-made">Invite code <b>{{ m.code }}</b> (shown only now).<br>
          Link: <a [href]="m.link">{{ m.link }}</a>
          <button class="secondary tight" type="button" style="margin-left:8px" (click)="copy(m.link)">{{ copied() ? 'Copied' : 'Copy link' }}</button>
        </div>
      }
      <app-msg [msg]="msg()" />
      @if (invites().length) {
        <h3>Invites</h3>
        <table>
          <thead><tr><th>For</th><th>Made</th><th>Status</th><th></th></tr></thead>
          <tbody>
            @for (i of invites(); track i.id) {
              <tr>
                <td>{{ i.note || '—' }}</td>
                <td class="small">{{ i.created_at.slice(0, 10) }}</td>
                <td class="small">{{ i.used_by ? 'Used by ' + i.used_by : 'Not used yet' }}</td>
                <td>@if (!i.used_by) { <button class="secondary tight" type="button" (click)="revoke(i.id)">Cancel</button> }</td>
              </tr>
            }
          </tbody>
        </table>
      }
    </div>
  `,
})
export class InvitesPanel implements OnInit {
  private api = inject(Api);
  protected note = '';
  protected readonly busy = signal(false);
  protected readonly invites = signal<Invite[]>([]);
  protected readonly made = signal<{ code: string; link: string } | null>(null);
  protected readonly copied = signal(false);
  protected readonly msg = signal<Msg | null>(null);

  async ngOnInit() { await this.load(); }

  private async load() {
    try { this.invites.set((await this.api.invites()).invites); }
    catch (e) { this.msg.set({ kind: 'bad', text: (e as ApiError).message }); }
  }

  async create() {
    this.busy.set(true); this.msg.set(null); this.copied.set(false);
    try {
      const r = await this.api.createInvite(this.note.trim());
      this.made.set({ code: r.code, link: location.origin + r.link });
      this.note = '';
      await this.load();
    } catch (e) { this.msg.set({ kind: 'bad', text: (e as ApiError).message }); }
    finally { this.busy.set(false); }
  }

  async revoke(id: number) {
    try { await this.api.revokeInvite(id); await this.load(); }
    catch (e) { this.msg.set({ kind: 'bad', text: (e as ApiError).message }); }
  }

  async copy(text: string) {
    try { await copyText(text); this.copied.set(true); }
    catch { this.msg.set({ kind: 'bad', text: 'Could not copy. Touch and hold the invite link to copy it.' }); }
  }
}
