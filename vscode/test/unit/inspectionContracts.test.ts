import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, it } from "vitest";
import type { InspectionProperty } from "../../src/protocol/generated";

const inspection = {
  name: "UIA values",
  typeName: "list",
  kind: "array",
  children: [
    { name: "0", typeName: "str", kind: "scalar", value: "Sign in" },
    { name: "1", typeName: "NoneType", kind: "scalar", value: null },
    { name: "2", typeName: "UIA", kind: "unavailable", status: "Provider unavailable" },
    { name: "3", typeName: "IUnknown", kind: "object", status: "Opaque external UIA value" },
  ],
} satisfies InspectionProperty;

it("shares bounded external UIA property examples with Python", () => {
  const fixture = JSON.parse(readFileSync(
    resolve(__dirname, "../../../python/tests/contract/fixtures/inspection-property.json"), "utf8",
  ));
  expect(inspection).toEqual(fixture);
});
