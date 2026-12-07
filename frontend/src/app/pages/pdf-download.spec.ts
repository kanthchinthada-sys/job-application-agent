import { TestBed } from '@angular/core/testing';

import { button, settle, setup, text } from '../testing/setup';
import { PdfDownload } from './pdf-download';

const pdf = new Blob(['%PDF-1.7'], { type: 'application/pdf' });
const filename = 'resume-example-v3.pdf';
const headers = { 'Content-Disposition': `attachment; filename="${filename}"` };
const shareDescriptor = Object.getOwnPropertyDescriptor(navigator, 'share');
const canShareDescriptor = Object.getOwnPropertyDescriptor(navigator, 'canShare');

afterEach(() => {
  if (shareDescriptor) Object.defineProperty(navigator, 'share', shareDescriptor);
  else Reflect.deleteProperty(navigator, 'share');
  if (canShareDescriptor) Object.defineProperty(navigator, 'canShare', canShareDescriptor);
  else Reflect.deleteProperty(navigator, 'canShare');
  vi.unstubAllGlobals();
});

function render(mobile: boolean, supported = true) {
  const { http } = setup([PdfDownload]);
  const share = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal('matchMedia', (query: string) => ({ matches: mobile && query === '(display-mode: standalone)' }));
  Object.defineProperty(navigator, 'share', { configurable: true, value: share });
  Object.defineProperty(navigator, 'canShare', { configurable: true, value: () => supported });
  const fixture = TestBed.createComponent(PdfDownload);
  fixture.componentRef.setInput('documentId', 31);
  fixture.detectChanges();
  return { fixture, http, share };
}

describe('PdfDownload', () => {
  it('shares the generated PDF bytes and filename from a fresh tap in the mobile app', async () => {
    const { fixture, http, share } = render(true);
    button(fixture, 'Download PDF').click();
    const request = http.expectOne('/documents/31/pdf');
    expect(request.request.responseType).toBe('blob');
    request.flush(pdf, { headers });
    await settle(fixture);
    expect(share).not.toHaveBeenCalled();
    expect(fixture.nativeElement.querySelector('a[download]').getAttribute('href')).toBe('/documents/31/pdf?force_download=1');
    button(fixture, 'Save or share PDF').click();
    const [file] = (share.mock.calls[0][0] as ShareData).files!;
    expect(file).toBeInstanceOf(File);
    expect([file.name, file.type, file.size]).toEqual([filename, 'application/pdf', pdf.size]);
    http.verify();
  });

  it('offers a forced browser download when the native share API cannot handle the file', async () => {
    const { fixture, http, share } = render(true, false);
    button(fixture, 'Download PDF').click();
    http.expectOne('/documents/31/pdf').flush(pdf, { headers });
    await settle(fixture);
    expect(fixture.nativeElement.querySelector('a[download]').getAttribute('href')).toBe('/documents/31/pdf?force_download=1');
    expect(fixture.nativeElement.querySelector('a[target="_blank"]').getAttribute('href')).toBe('/documents/31/export');
    expect(share).not.toHaveBeenCalled();
  });

  it('shows server errors and the browser fallback when the PDF could not be made', async () => {
    const { fixture, http } = render(true);
    button(fixture, 'Download PDF').click();
    const error = new Blob([JSON.stringify({ detail: 'This version does not fit two pages.' })], { type: 'application/json' });
    http.expectOne('/documents/31/pdf').flush(error, { status: 409, statusText: 'Conflict' });
    await settle(fixture);
    expect(text(fixture)).toContain('This version does not fit two pages.');
    expect(text(fixture)).toContain('Open PDF in browser');
  });

  it('discards a pending request for a version the user has switched away from', async () => {
    const { fixture, http, share } = render(true);
    button(fixture, 'Download PDF').click();
    const previous = http.expectOne('/documents/31/pdf');
    fixture.componentRef.setInput('documentId', 32);
    await settle(fixture);
    previous.flush(pdf, { headers });
    await settle(fixture);
    expect(text(fixture)).not.toContain('Save or share PDF');
    button(fixture, 'Download PDF').click();
    http.expectOne('/documents/32/pdf').flush(pdf, { headers });
    await settle(fixture);
    expect(share).not.toHaveBeenCalled();
  });

  it('keeps the direct download link on desktop', () => {
    const { fixture, http } = render(false);
    const link = fixture.nativeElement.querySelector('a[download]') as HTMLAnchorElement;
    expect(link.getAttribute('href')).toBe('/documents/31/pdf');
    http.expectNone('/documents/31/pdf');
  });
});
