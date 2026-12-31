export default {
    __search: '',
    init() {
        // Only root routers actively watch the route store and handle navigation.
        // Nested (child) routers are passive — they get re-rendered by the parent
        // router via {% router_view %} and receive _remaining_path through context.
        if (this.is_root_router) {
            this.__search = this.$store.route.search
            this.$watch('$store.route.path + $store.route.search', () => {
                const {path, search, changedBy} = this.$store.route
                Tetra.debug('Router path changed:', path, search)
                const searchChanged = this.__search !== search
                this.__search = search
                // A routed component that only changes the query has already handled it, and
                // must not be rendered from scratch.
                const isHandled = changedBy && this.__rootEl.contains(changedBy)
                if (this.current_path !== path || (searchChanged && !isHandled)) {
                    this.handleRouteChange(path)
                }
            })
        }
    },
    async handleRouteChange(newPath) {
        // Guard: only root routers handle route changes
        if (!this.is_root_router) return;

        // Update current path immediately (optimistic)
        this.current_path = newPath

        // Trigger component refresh from server.
        // The server re-runs navigate() in load() and matches the new route,
        // then {% router_view %} renders the matched component (including any
        // nested child routers that handle sub-routes).
        await this._updateHtml()
    }
}
