// The POS area of Pragma: its own menu behind the HR | POS switch.
import { posHomePage } from './home';
import { posSettingsPage } from './settings';
import { posCashiersPage } from './cashiers';
import { posProductsPage, posCategoriesPage } from './products';
import { posPricesPage } from './prices';
import { posTillPage } from './till';
import { posSalesPage, posShiftsPage } from './sales';
import { posStockPage, posStockDocsPage, posPurchasePage } from './stock';

export const POS_PAGES = [posHomePage, posTillPage, posSalesPage, posShiftsPage, posStockPage, posStockDocsPage, posPurchasePage, posProductsPage, posCategoriesPage, posPricesPage, posCashiersPage, posSettingsPage];
