import type { Me, Row } from '../supa';
import { homePage } from './home';
import { schedulePage } from './schedule';
import { clockPage } from './clock';
import { attendancePage } from './attendance';
import { reviewPage, correctionsPage } from './review';
import { storesPage, templatesPage } from './setup-stores';
import { leavePage, claimsPage } from './leave';
import { leaveTypesPage, claimTypesPage, holidaysPage, departmentsPage } from './setup-leave';
import { shiftChangesPage, movesPage, coveragePage, captainsPage, meetingPage } from './scheduling';
import { rosterPage, salesPage } from './roster';
import { employeesPage, usersPage, rolesPage, auditPage } from './setup-people';
import { promotionsPage, contractsPage, disciplinaryPage, assetsPage, offboardingPage, dataUpdatesPage, photoRequestsPage, hoRolesPage } from './people';
import { recruitmentPage, onboardingPage, probationReviewsPage, contractDocsPage, outboxPage } from './hiring';
import { faceChecksPage } from './setup-face';
import { laborPage, payrollPage, baristaReportPage } from './reports';
import { POS_PAGES } from '../pos/pages';
import { serviceRecordPage, certificatesPage, birthdaysPage, baristaEmailsPage, headcountPage, completenessPage } from './people-reports';

export interface Ctx {
  me: Me;
  stores: Row[];        // every store the login can read
  scopeStores: Row[];   // stores the login manages (all for HR roles)
}

export interface Page {
  key: string;
  title: string;
  icon: string;
  section: string;
  tab?: boolean;
  /** Which side of the HR | POS switch the page lives on (HR when left out). */
  area?: 'hr' | 'pos';
  render: (el: HTMLElement, ctx: Ctx, params: URLSearchParams) => void | Promise<void> | (() => void) | Promise<(() => void) | void>;
}

export const WEB_PAGES: Page[] = [
  homePage, schedulePage, rosterPage, coveragePage, shiftChangesPage, movesPage, clockPage, meetingPage, attendancePage, reviewPage, correctionsPage,
  leavePage, claimsPage,
  contractsPage, promotionsPage, disciplinaryPage, assetsPage, offboardingPage, dataUpdatesPage, photoRequestsPage,
  recruitmentPage, onboardingPage, probationReviewsPage, contractDocsPage, outboxPage,
  laborPage, payrollPage, baristaReportPage,
  serviceRecordPage, certificatesPage, birthdaysPage, baristaEmailsPage, headcountPage, completenessPage,
  storesPage, captainsPage, templatesPage, salesPage, employeesPage, departmentsPage, hoRolesPage, leaveTypesPage, claimTypesPage, holidaysPage, usersPage, rolesPage, faceChecksPage, auditPage,
  ...POS_PAGES,
];

export const areaOf = (p: Page) => p.area ?? 'hr';

export const badgesChanged = () => window.dispatchEvent(new Event('arusta:badges'));

/** A <select> of stores in scope. */
export function storeSelect(ctx: Ctx, value: string, opts: { all?: boolean; name?: string } = {}) {
  const list = ctx.scopeStores;
  return `<select name="${opts.name ?? 'store'}" class="sel">${opts.all ? `<option value="">All my stores</option>` : ''}${list
    .map((s) => `<option value="${s.id}" ${s.id === value ? 'selected' : ''}>${s.name}${s.is_test ? ' (practice)' : ''}</option>`)
    .join('')}</select>`;
}

/** Keep page filters in the URL so links (e.g. from Home tiles) open the right view. */
export function setParams(key: string, params: Record<string, string>) {
  const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== '')).toString();
  history.replaceState(null, '', `#/${key}${qs ? '?' + qs : ''}`);
}
