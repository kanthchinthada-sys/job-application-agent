import { Component, computed, inject, input, signal } from '@angular/core';

import { Api } from '../api';

interface DownloadState {
  id: number;
  loading?: boolean;
  file?: File;
  error?: string;
  showOptions?: boolean;
}

@Component({
  selector: 'app-pdf-download',
  styles: [`:host { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 8px; min-width: 0; }
            .save-options { flex-basis: 100%; min-width: 0; margin: 0; }
            .save-options a { overflow-wrap: anywhere; }`],
  template: `
    @if (mobile) {
      @let download = current();
      <button type="button" [class.primary]="primary()" [class.secondary]="!primary()"
              [disabled]="download?.loading" (click)="download?.file ? share(download.file) : prepare()"
              [attr.data-testid]="primary() ? 'download-pdf' : null">
        {{ download?.file ? 'Save or share PDF' : download?.loading ? 'Preparing PDF…' : 'Download PDF' }}
      </button>
      @if (download?.showOptions) {
        <div class="panel save-options">
          @if (download?.loading) {
            <p class="hint" role="status">Preparing the file can take a few seconds.</p>
          } @else if (download?.error; as error) {
            <p class="hint warn-text" role="status">{{ error }}</p>
          } @else if (download?.file) {
            <p class="hint">On iPhone, choose Save to Files in the share menu.</p>
          }
          <div class="actions">
            <a class="button" [href]="fallbackUrl()" download>Download file</a>
            <a class="button" [href]="browserUrl()" target="_blank" rel="noopener">Open PDF in browser</a>
          </div>
          @if (standalone) {
            <p class="hint">If the app opens a preview without a save option, touch and hold
              <b>Open PDF in browser</b>, copy the link, and paste it into Safari or Chrome.
              You may need to sign in again.</p>
          }
        </div>
      }
    } @else {
      <a class="button" [class.primary]="primary()" [href]="url()" download
         [attr.data-testid]="primary() ? 'download-pdf' : null">Download PDF</a>
    }
  `,
})
export class PdfDownload {
  private readonly api = inject(Api);
  private readonly state = signal<DownloadState | null>(null);

  readonly documentId = input.required<number>();
  readonly primary = input(true);
  protected readonly url = computed(() => `/documents/${this.documentId()}/pdf`);
  protected readonly fallbackUrl = computed(() => `${this.url()}?force_download=1`);
  protected readonly browserUrl = computed(() => `/documents/${this.documentId()}/export`);
  protected readonly current = computed(() => {
    const state = this.state();
    return state?.id === this.documentId() ? state : null;
  });
  protected readonly standalone = (navigator as Navigator & { standalone?: boolean }).standalone === true ||
    !!window.matchMedia?.('(display-mode: standalone)').matches;
  protected readonly mobile = this.standalone || !!window.matchMedia?.('(pointer: coarse)').matches;
  private readonly useShare = typeof navigator.share === 'function' && typeof navigator.canShare === 'function';

  protected async prepare() {
    const id = this.documentId();
    if (this.current()?.loading) return;
    if (!this.useShare) {
      this.state.set({ id, showOptions: true, error: 'Use Download file or open the PDF in your browser.' });
      return;
    }
    const request = { id, loading: true, showOptions: true };
    this.state.set(request);
    try {
      const file = await this.api.documentPdf(request.id);
      if (this.current() !== request) return;
      const supported = navigator.canShare({ files: [file] });
      this.state.set(supported ? { id, showOptions: true, file } : {
        id, showOptions: true, error: 'This browser cannot share the file directly. Try the options below.',
      });
    } catch (error) {
      if (this.current() === request) this.state.set({
        id, showOptions: true, error: error instanceof Error ? error.message : 'Could not prepare the PDF. Try again.',
      });
    }
  }

  protected async share(file: File) {
    const ready = this.current();
    try {
      // This tap supplies a fresh user gesture even if the PDF took a while to generate.
      await navigator.share({ files: [file] });
    } catch (error) {
      if (ready && this.current() === ready && !(error instanceof DOMException && error.name === 'AbortError')) {
        this.state.set({ ...ready, error: 'Could not open the save menu. Try again or download the file.' });
      }
    }
  }
}
