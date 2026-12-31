(() => {
  let __script = {{ component_script|safe }}
  let __serverMethods = {{ component_server_methods|safe }}
  let __serverProperties = {{ component_server_properties|safe }}
  let __componentMetadata = {{ component_metadata|safe }}
  let __componentName = '{{ component_name|safe }}'
  const register = () => {
    Tetra.makeAlpineComponent(
      __componentName,
      __script,
      __serverMethods,
      __serverProperties,
      __componentMetadata,
    )
  }
  if (window.Tetra?.isInitialized) {
    // This script was loaded later, for a component that is new on the page
    register()
  } else {
    window.document.addEventListener('alpine:init', register)
  }
})();