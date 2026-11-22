Todo items that are completed

- [x] A "my food" page and icon in the side bar which provides a folder tree organization.  The folder names and hierarchy are purely user defined.  Leaf items may be recipes, meals, or batches.  Items may also be searches or constraint sets.  New folders and leaf items can be added from this tree view and when viewing entities, a "my food" button will be an entry to add the currently viewed entity to the tree.

- [x] When viewing an entity, the "Share..." button should offer that entity as the default thing to share.  And, a list of "friends" should be available and provide entry completion to state who gets the shared item.

- [x] A "tags" page and icon in the side bar which allows browsing by tags, ie, navigating between tags and items.  Include also a "tag cloud" sizing tags by their relative number of applications.  When a list of tags is shown on any entity page, these tags should be links into this tag navigation page.

- [x] Add nutrition attributes to constraint selection in both per-portion absolute measures or percent daily measures.  For example, to add a constraint that recipes must have zero cholesterol.

- [x] Add different sort orderings for recipe listings including time since last made, number of times made, ratings, cost, calories, nutrition attributes.  Any selected orderings should be reversible.

- [x] It should be possible to attribute tags to catalog entities without needing to copy in the same manner that notes can be added to catalog entities.

- [x] Feat: Add "Time added" to the sort ordering and include the time an item was added to `feed-me` as metadata, if that is not already recorded.

- [x] Bug: Entering text into the "Ask feed-me" and then flipping my window manager between virtual desktops before hitting "Queue request" causes the text to be removed from the entry.  The text should stay there until submitted or if the user explicitly deletes it.

- [x] Feat: I want a way for the PWA users to provide recipes and menus that get promoted to the "catalog" status and to have a way to dump items in the catalog in the database to JSON files in `src/feed_me/catalog/`.  This feature needs some mediation between PWA user and backend admin.  For now, access to the backend via the invite code is enough authorization to promote recipes in the PWA account to the catalog.  However, a new item needs a slug for the file name and the PWA needs a way for the user to supply that.  Not all new items should be offered so the page used to edit an item needs a checkbox with "Suggest for catalog" (or similar wording).  Any items that are added via "Ask feed-me" LLM assistance should be automatically promoted to being suggested for the catalog.  When an item is suggested it will be marked in the backend database as such and a "review catalog suggestions" queue will hold these suggestions.  A `feed-me` CLI backend command will be added to let the admin review this queue.  Reviewing a suggested catalog item results in one of these outcomes: leaving it for later, dropping it, accepting it, editing it via a human-friendly text representation loaded into the user's `EDITOR`.  If the "Suggest for catalog" checkbox is checked, a "slug" text entry should be shown so the user may enter a unique file name.  This can offer a slug based on washing the item name.  When "Ask feed-me" LLM assistance generates recipes, the LLM should provide this unique slug.  Items that are suggested for the catalog should carry metadata recording which user produced the items be that directly or via LLM assistance.

- [x] Feat: For now, I intend to run the `feed-me` back end on my home LAN or on my tailscale.  A given client device may switch between LAN and my tailnet.  If it is compatible with the "invite code" based auth, allow the user to specify more than one "Backend account" URL and have the PWA try each URL in that list until it finds one that answers and for which the PWA's invite code works.  The `feed-me serve` then needs a way to specify multiple bind address/port pairs.

- [x] Feat: If not already supported, `feed-me serve` should work when the server is behind an Apache ProxyPass directive (or similar with other web servers) or a tailscale "serve" alias.  Besides these middlemen changing the hostname and port number in the apparent URL, the ProxyPass case can mean that the apparent URL has a non-root path part.
