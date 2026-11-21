Let's make a recipe and meal prep application with sharing named `feed-me`

I'll first describe some basic features.

- Add, change, remove, search, import, export, share, edit, modify recipes, and different types of sets of recipes.

- Generate shopping list for a given set of recipes, with a portion multiplier. 

- Generate meal prep task timeline for a set of recipes. 

- Individual recipes, sets of recipes, shopping lists, meal prep task timelines all first class entities.

- Entities can be stored, shared, rated, and created and consumed.

- Ratings can be applied to entities along several dimensions, ease of prep, enjoyment of consumption.  Ratings are associated with a user and keep that provenance.

- Metadata about entities and their creation and consumption including origin is kept and may be shared including ethnicity, style, calories, prep time both estimated and actual, date prepared and date consumed.  

- Entities also carry tags and tags may also have tags in order to make sets.

- The primary user interface is a stand-alone PWA compatible with Firefox and Chrome (at least).  Browser local storage holds all information.  User can edit, create, copy/fork recipes, define sets of recipes, have the app generate and the user may modify shopping lists across sets or sets of sets of recipes, and similarly generate and modify prep task timelines.
 
- A Python + flask + sqlite backend service may optionally be used by a PWA to backup a user's data, update database of entities, share entities with other users.  For example, entity ratings of one user can be uploaded to the service and  made available for sharing with select other users and users may down share ratings of others into the PWA.  Likewise, entities and other metadata can be shared.  Some sharing will involve a shared document model such as combining shopping lists.

- With this backend comes a need for security.  Users should be secure in their data only being shared with others that the user authorizes.  Authentication and identity is also needed.  The auth should be simple for the user and the PWA hold and apply auth transparently for future use.  The user authorizes sharing by associating another user's name to entities.  This association should be done in some hierarchical manner to allow easy sharing of broad parts of the data while also allowing sharing of specific parts.  Actual sharing occurs by operations in the backend.  A user may modify an item shared with that user or by that user to others and notice of this modification and the changes itself may be shared along those lines.

The entities of the system are:

- "equipment" : cookware, appliances, tools and other things needed to prepare recipes.  Required equipment is part of a recipe and a user may list what equipment they have and that may be used to constrain which recipes to consider for any given purpose.

- "ingredient" : an atom of foodstuff as either needed by a recipe, or needed to be acquired, or that the user has on hand.  An ingredient has a name and various attributes such as description, calorie content per unit measure, brief description and ways the ingredient is commonly used and a link to an associated wikipedia article if one exists.

- "recipe" : a single-dish recipe, ingredients, total calories and breakdown of vitamins, minerals, salt, carbs, fats, cholesterol, etc, preparation instructions, preparation time line, shopping list, all parameterized by number of portions.  A recipe has typed metadata such as ethnicity, style, the set of applicable "Plant-to-Animal Dietary Spectrum" categories, a type (snack, lunch, dessert, etc)

- "meal" : a type of set of recipes combined by the program or the user to prepare and consume in one setting.  This may have metadata describing occasion (a particular cultural holiday or event (Thanksgiving, birthday, etc), a type (snack, appetizer, main course, dessert, breakfast, lunch, etc).

- "week" : a type set of recipes intended to prepare food for a week or other time period where the meals are prepared in advance, stored and then consumed over some period.  The driving thought here is preparing lunches for the work week but it may be used for there cases and a more general name than "week" should be chosen.

- "shopping list" : the ingredients for a recipe or set of recipes, either typed or generic, are combined and listed to enable easy finding while shopping.  The list should be organized by typical grocery store layout.  While a shopping list is being used, it should provide checkboxes to mark off the item as the shopper grabs them.  A shopping list may also include equipment and when listed the user is given the option to add an item of equipment to what the user has on hand.  This ownership is remembered so that the equipment can be considered for later constraint-baesd searches.

- "prep timeline" : a time-ordered set of steps to take with estimated times to start them and estimated duration parameterized by either a start time, defaulting to "now" when a "start" button is pressed, or an entered time or governed by a "finish by" time.  

- "constraint" : more on this below but a set of statements in terms of comparisons to data to use to select entities by solving a constraint problem.

- "note" : all entities can have zero or more user-provided notes added.  A note may be text and/or photo.

The app will record entities both as a type or class and as instances thereof.  For example, a shopping list is stored as a class of attributes and when used for shopping the user effectively makes an instance that is modified by checking the checkboxes.  Times of shopping are recorded.  Possible future extension may allow scanning item barcode, storing prices and other metadata.  Likewise, each recipe or set of recipes have instances when the user prepares the food.  The app will allow recording data about those instances such as actual prep time, eg as measured by the user checking off checkboxes on the instance of the associated prep timeline.  Such time measurements can be used to update estimated times next time the timeline is followed.

The PWA will provide various ways to discover recipes and sets of recipes.  Keyword searching on recipe titles, tags, ingredients and metadata such as ratings, ethnicity, style, occasion, meal type, origin will be one way.  Browsing associations such as following recipe to tag to set of recipes with that tag will be supported.  Browsing recipes recently prepared by self or as shared by others.  And, a constrain-based selection will be provided.  Constraints can be defined in terms of the various metadata, ingredients on hand, frequency of or time since past use, time to prepare, ingredients cost.

The CLI from the Python backend will have the ability to import and export entities.  For example, dumping and loading all a portion of a user's data to JSON or adding new recipes or other entities.  The PWA can be used to capture information about a recipe from some external source and upload that to the backend.  There it will enter a queue for processing into user data.  For example, the user may upload a URL to an online recipe or may take a photo of a prepared meal.  This conversion queue will be processed with help from an LLM and the backend will use simonw's `llm` package for that.  After LLM has translated the request to `feed-me` data, the user will have the result added to their data so that next time the PWA connects, it will download the results.  The admin of the backend may allow automated LLM processing or manually kick off processing of individual requests or until the queue is drained.

An initial, large and over time growing set of recipes will be provided by `feed-me` that cover a broad ethnic variety (Japanese, Mediterranean, Greek, Indian, Mexican) and fusions with spanning Plant-to-Animal Dietary Spectrum, vegan, vegetarian, dairy, fish, chicken, pork, beef etc preferences.  The PWA will provide the user a setting to include these pre-defined recipes by selecting among ethnicity, dietary spectrum and other dimensions.  Later, unchecking these settings will remove the entries after asking to remove all of those unchecked or keep any that have been prepared or edited.

The PWA should display a version and a build time stamp on its initial page.  During development we will make changes to the PWA and want to assure it properly updates after its online page is updated.  An explicit update mechanism should be included early on and not just rely on the mobile or desktop browser updating on refresh.  During early development we will try to retain user data but if some change is needed we will not worry about schema evolution and it is okay to drop obsolete PWA data stores in those cases.  As development becomes more mature, we will make schema evolution a priority.

Here is one example use case.  My wife and I want to try to make a mostly vegetarian meal for Thanksgiving and want some ideas for relatively easy recipes.  They do not need to be traditional Thanksgiving dishes but we want something in the spirit of the holiday and with some variety.  It will be just the two of us and producing leftovers is okay. I am from an American and she a Japanese upbringing and a mix of dishes in either style are welcome including Mediterranean and Indian.  She is a good cook especially of Japanese meals, I can cook if given direction or follow a recipe.  We are not interested in vegetarian dishes that tries to mimic meat dishes.  Something like "tofurkey" is not interesting.  We are interested in one or two dessert dishes as well as snacks and main meal.  Our kitchen has a gas stove and oven, a toaster oven, microwave, air fryer and single pan induction cook top, stand mixer, blender, food processor and various other kitchen tools.  I would go to the `feed-me` PWA on my phone or desktop, enter my constraints, or go to the saved constraints I entered last thanksgiving and use those as-is or modify them, search for recipes or browse previously defined and matching meal sets, select one, possibly modify it, possibly modify specific recipes, set number of portions.  I'd then generate a shopping list, mark off what I already have on hand and do my shopping.  As I shopped I'd check off items, scan some barcodes to record details for an purchased ingredient.  I'd then generate a trial prep task timeline, change from it being generated for "now" to being generated so the meal is ready at 5pm.  It'd then start on the pre-prep and check off tasks as I started or completed them.  The next day I'd revisit my phone to find the prep task timeline and when I need to start the day-of-meal prep and continue working through the task list.  Each task completed as a checkbox would record the time it was done and as the task completion time may differ, then next year if I use the same meal or recipes, a more accurate time can be estimated.  After prep I can give feedback about which parts were easy or difficult.  After the meal I can give feedback about how enjoyable it was. 
