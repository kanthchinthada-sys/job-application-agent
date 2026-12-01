import { Component, computed, inject, input, signal } from '@angular/core';

import { Api } from '../api';

interface DownloadState {
  id: number;
  loading?: boolean;
  file?: File;
  error?: string;
}

@Component({
  selector: 'app-pdf-download',
  styles: [':host { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 8px; }'],
  template: `
    @if (useShare) {
      @let download = current();
      <button type="button" [class.primary]="primary()" [class.secondary]="!primary()"
              [disabled]="download?.loading" (click)="download?.file ? share(download.file) : prepare()"
        [attr.data-testid]="primary() ? 'download-pdf' : null">
        {{ download?.file ? 'Save or share PDF' : download?.loading ? 'Preparing PDF…' : 'Download PDF' }}
      </button>
      @if (download?.error; as error) {
        <span class="small warn-text" role="status">{{ error }}</span>
      }
      @if (download?.file || download?.error) {
        <a class="button" [href]="fallbackUrl()" download>Download file</a>
      }
    } @else {
      <a class="button" [class.primary]="primary()" [href]="mobile ? fallbackUrl() : url()" download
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
  protected readonly current = computed(() => {
    const state = this.state();
    return state?.id === this.documentId() ? state : null;
  });
  protected readonly mobile = (navigator as Navigator & { standalone?: boolean }).standalone === true ||
    !!window.matchMedia?.('(display-mode: standalone)').matches || !!window.matchMedia?.('(pointer: coarse)').matches;
  protected readonly useShare = this.mobile && typeof navigator.share === 'function' && typeof navigator.canShare === 'function';

  protected async prepare() {
    const request = { id: this.documentId(), loading: true };
    if (this.current()?.loading) return;
    this.state.set(request);
    try {
      const file = await this.api.documentPdf(request.id);
      if (this.current() !== request) return;
      const supported = navigator.canShare({ files: [file] });
      this.state.set(supported ? { id: request.id, file } : {
        id: request.id, error: 'This device can save the PDF using its browser download option.',
      });
    } catch {
      if (this.current() === request) this.state.set({ id: request.id, error: 'Could not prepare the PDF. Try again.' });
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
