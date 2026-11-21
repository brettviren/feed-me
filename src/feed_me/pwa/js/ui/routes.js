import { home } from './home.js';
import { recipesList, recipeView, recipeEdit } from './recipes.js';
import { setsList, setView } from './sets.js';
import { constraintsList, finder } from './plan.js';
import { listsList, listView } from './lists.js';
import { prepsList, prepView } from './preps.js';
import { kitchenView } from './kitchen.js';
import { ingredientView } from './ingredient.js';
import { shareView } from './share.js';
import { moreView, importView, settingsView } from './more.js';
import { tagsView, tagView } from './tags.js';
import { myFoodView } from './myfood.js';

// [pattern, view(ctx, ...params)] - first match wins
export const routes = [
  [/^\/$/, home],
  [/^\/recipes$/, recipesList],
  [/^\/recipe\/new$/, (ctx) => recipeEdit(ctx, null)],
  [/^\/recipe\/([^/]+)\/edit$/, recipeEdit],
  [/^\/recipe\/([^/]+)$/, recipeView],
  [/^\/ingredient\/([^/]+)$/, ingredientView],
  [/^\/myfood$/, myFoodView],
  [/^\/sets$/, setsList],
  [/^\/set\/([^/]+)$/, setView],
  [/^\/find$/, constraintsList],
  [/^\/find\/run$/, finder],
  [/^\/lists$/, listsList],
  [/^\/list\/([^/]+)$/, listView],
  [/^\/preps$/, prepsList],
  [/^\/prep\/([^/]+)$/, prepView],
  [/^\/kitchen$/, kitchenView],
  [/^\/share$/, shareView],
  [/^\/import$/, importView],
  [/^\/tags$/, tagsView],
  [/^\/tag\/([^/]+)$/, tagView],
  [/^\/settings$/, settingsView],
  [/^\/more$/, moreView],
];
