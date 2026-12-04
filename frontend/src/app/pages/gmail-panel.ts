import { Component, inject, OnInit, signal } from '@angular/core';
import { DatePipe } from '@angular/common';

import { Api, ApiError } from '../api';
import { GmailConnection } from '../models';
import { Msg, MsgBox } from '../ui';

@Component({
  selector: 'app-gmail-panel',
  imports: [DatePipe, MsgBox],
  template: `
    <div class="card" data-testid="gmail-panel">
      <h2>Gmail confirmations</h2>
      <p class="hint">Automatically mark saved applications as submitted when Gmail contains a confirmation
        for the same employer and role. The app checks every five minutes while it is running.</p>

      @if (!isLoopback) {
        <p class="hint">Open the app at <code>http://127.0.0.1</code> to manage the Gmail connection.</p>
      } @else if (connection(); as gmail) {
        @if (!gmail.configured) {
          <p class="hint">Add a Google Desktop OAuth client file at <code>data/gmail-client.json</code>.
            <a href="https://developers.google.com/workspace/gmail/api/quickstart/python#authorize_credentials_for_a_desktop_application"
               target="_blank" rel="noopener noreferrer">Google setup instructions</a></p>
        }
        @if (gmail.email) {
          <p class="small">Connected as <strong>{{ gmail.email }}</strong></p>
          @if (gmail.last_check; as check) {
            <p class="hint">Last checked {{ check.at | date:'short' }}. {{ check.confirmed }} confirmed,
              {{ check.ambiguous }} ambiguous.
              @if (check.unmatched) { {{ check.unmatched }} receipts without a matching application. }
              @if (check.skipped) { {{ check.skipped }} messages could not be opened. }
            </p>
            @if (check.error) { <p class="warn-text">{{ check.error }}</p> }
          }
          <div class="row">
            <button class="primary tight" type="button" [disabled]="busy() || !gmail.configured" (click)="check()">
              Check Gmail now
            </button>
            @if (gmail.last_check?.error) {
              <button class="secondary tight" type="button" [disabled]="busy() || !gmail.configured" (click)="connect()">
                Reconnect Gmail
              </button>
            }
            <button class="secondary tight" type="button" [disabled]="busy()" (click)="disconnect()">Disconnect Gmail</button>
          </div>
        } @else if (gmail.configured) {
          <button class="primary" type="button" [disabled]="busy()" (click)="connect()">Connect Gmail</button>
        }
      }
      <app-msg [msg]="message()" />
    </div>
  `,
})
export class GmailPanel implements OnInit {
  private readonly api = inject(Api);
  protected readonly isLoopback = location.protocol === 'http:' && location.hostname === '127.0.0.1';
  protected readonly connection = signal<GmailConnection | null>(null);
  protected readonly message = signal<Msg | null>(null);
  protected readonly busy = signal(false);

  async ngOnInit() {
    if (this.isLoopback) await this.run(async () => this.connection.set(await this.api.gmailStatus()));
  }

  async connect() {
    await this.run(async () => {
      const result = await this.api.gmailConnect();
      location.assign(result.authorization_url);
    });
  }

  async check() {
    await this.run(async () => {
      const check = await this.api.gmailCheck();
      this.connection.update(connection => connection && { ...connection, last_check: check });
      if (!check.error) this.message.set({
        kind: 'ok',
        text: check.confirmed ? `Confirmed ${check.confirmed} application(s). See the Applications page.`
          : 'No new application confirmations matched.',
      });
    });
  }

  async disconnect() {
    await this.run(async () => {
      await this.api.gmailDisconnect();
      this.connection.set(await this.api.gmailStatus());
      this.message.set({ kind: 'ok', text: 'Gmail disconnected from this workspace.' });
    });
  }

  private async run(action: () => Promise<void>) {
    this.busy.set(true);
    this.message.set(null);
    try {
      await action();
    } catch (error) {
      this.message.set({ kind: 'bad', text: (error as ApiError).message });
    } finally {
      this.busy.set(false);
    }
  }
}
