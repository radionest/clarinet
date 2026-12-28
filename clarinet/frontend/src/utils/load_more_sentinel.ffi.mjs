export function register() {
  if (customElements.get("clarinet-sentinel")) {
    return;
  }

  class ClarinetSentinel extends HTMLElement {
    static observedAttributes = ["data-loaded"];

    connectedCallback() {
      this.observer = new IntersectionObserver(
        (entries) => {
          for (const entry of entries) {
            if (entry.isIntersecting) {
              this.dispatchEvent(
                new CustomEvent("clarinet-sentinel-visible", { bubbles: true }),
              );
            }
          }
        },
        { rootMargin: "400px" },
      );
      this.observer.observe(this);
    }

    attributeChangedCallback() {
      this.observer?.disconnect();
      this.observer?.observe(this);
    }

    disconnectedCallback() {
      this.observer?.disconnect();
    }
  }

  customElements.define("clarinet-sentinel", ClarinetSentinel);
}
