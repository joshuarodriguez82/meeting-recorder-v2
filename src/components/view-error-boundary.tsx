"use client";

import { Component, type ErrorInfo, type ReactNode } from "react";
import Button from "@cloudscape-design/components/button";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { Alerted } from "@/components/common/alerted";

interface Props {
  children: ReactNode;
  /** The page's name, so that it reads as one page and not the app. */
  viewName: string;
}

interface State {
  error: Error | null;
}

/**
 * Keeps an error in one page from taking the whole app down: only that
 * page is replaced, and the menu and a running recording stay. Trying
 * again draws it anew with the same data. So does leaving and coming
 * back, as each page has its own boundary. React has no hook for this.
 */
export class ViewErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(`[${this.props.viewName} view] crashed:`, error, info.componentStack);
  }

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    return (
      <Alerted header={`${this.props.viewName} could not be shown`}>
        <SpaceBetween size="s">
          <div>
            Something in it went wrong. The rest of the app works, and a recording goes on.
            If it keeps happening, export the diagnostics in Settings and report it.
          </div>
          <code className="path">{error.message || String(error)}</code>
          <Button onClick={() => this.setState({ error: null })}>Try again</Button>
        </SpaceBetween>
      </Alerted>
    );
  }
}
