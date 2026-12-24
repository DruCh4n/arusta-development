// The POS area of Arusta Development: its own menu behind the HR | POS switch.
import { posHomePage } from './home';
import { posSettingsPage } from './settings';
import { posCashiersPage } from './cashiers';
import { posProductsPage, posCategoriesPage } from './products';
import { posPricesPage } from './prices';

export const POS_PAGES = [posHomePage, posProductsPage, posCategoriesPage, posPricesPage, posCashiersPage, posSettingsPage];
