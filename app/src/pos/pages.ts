// The POS area of Pragma: its own menu behind the HR | POS switch.
import { posHomePage } from './home';
import { posSettingsPage } from './settings';
import { posCashiersPage } from './cashiers';
import { posProductsPage, posCategoriesPage } from './products';
import { posPricesPage } from './prices';
import { posTillPage } from './till';
import { posSalesPage, posShiftsPage } from './sales';

export const POS_PAGES = [posHomePage, posTillPage, posSalesPage, posShiftsPage, posProductsPage, posCategoriesPage, posPricesPage, posCashiersPage, posSettingsPage];
