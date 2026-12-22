package main

import "testing"

func TestArchitectureOutline(t *testing.T) {
	got := outlineFile("file.go", "// Package sample owns records.\npackage sample\nimport _ \"example.org/types\"\n//line wrong.go:990\ntype List[T any] struct{}\nfunc (l *List[T]) Read(){}\nfunc TestRecords(){}")
	if got.Error || got.Doc != "Package sample owns records." || got.Imports["example.org/types"] != 3 ||
		got.Symbols["List"] != 5 || got.Symbols["List.Read"] != 6 || got.Symbols["TestRecords"] != 7 {
		t.Fatal(got)
	}
	if !outlineFile("bad.go", "package unfinished\nfunc (").Error {
		t.Fatal("did not mark incomplete source")
	}
}

func TestAliasesAndShadowing(t *testing.T) {
	out := parse("app.go", `package app
import (
 d "example.org/client/diagnose"
 "example.org/client/api/v2"
 _ "example.org/client/tracing"
 "example.org/client-fork/x"
)
//line wrong.go:300
func Run() {
 d.Analyze()
 api.Find()
 x.Unrelated()
 _ = "d.StringLiteral"
 d := local()
 d.Shadow()
}`, request{Module: "example.org/client", Names: map[string]string{"api/v2": "api"}})
	refs := out.References
	if len(refs) != 5 || refs[3] != (reference{"diagnose", "Analyze", "Run", 10}) || refs[4].Name != "Find" {
		t.Fatalf("references: %+v", refs)
	}
}

func TestDeclarationChanges(t *testing.T) {
	a := parse("a.go", "package a\nconst (A=iota; B)\nfunc F() int {return 1}\ntype T struct{}\nfunc (*T) Read(){}\nfunc private(){}", request{})
	b := parse("b.go", "package a\nconst (A=iota; C; B)\n// note\nfunc F()int{return 2}\n type T struct { }\nfunc (*T) Read(){}", request{})
	if a.Error || b.Error || len(a.Declarations) != 6 {
		t.Fatal(a, b)
	}
	for name, change := range map[string]bool{"A": false, "B": true, "F": true, "T": false, "T.Read": false} {
		got := a.Declarations[name].Digest != b.Declarations[name].Digest
		if got != change {
			t.Errorf("%s changed=%v", name, got)
		}
	}
	if !parse("a.go", "package a\nfunc F(", request{}).Error {
		t.Fatal("accepted invalid syntax")
	}
}
