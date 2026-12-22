// impact-index extracts syntax from supplied source text. It never loads a Go
// package, runs project code, follows imports or resolves dependencies.
package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"go/ast"
	"go/format"
	"go/parser"
	"go/token"
	"os"
	"path"
	"strconv"
	"strings"
)

type request struct {
	Files        map[string]string
	Architecture bool
	// Set Module to inspect a consumer. Names maps package paths to declared names.
	Module string
	Names  map[string]string
}

// Keep the architecture response compact enough for a whole working tree.
// Positions are physical lines even when generated files have //line directives.
type outline struct {
	Doc     string         `json:",omitempty"`
	Imports map[string]int `json:",omitempty"`
	Symbols map[string]int `json:",omitempty"`
	Error   bool           `json:",omitempty"`
}

func outlineFile(filename, src string) outline {
	fs := token.NewFileSet()
	f, err := parser.ParseFile(fs, filename, src, parser.SkipObjectResolution|parser.ParseComments)
	if err != nil {
		return outline{Error: true}
	}
	line := func(pos token.Pos) int { return fs.PositionFor(pos, false).Line }
	result := outline{Doc: strings.TrimSpace(f.Doc.Text()), Imports: map[string]int{}, Symbols: map[string]int{}}
	for _, spec := range f.Imports {
		if name, err := strconv.Unquote(spec.Path.Value); err == nil {
			result.Imports[name] = line(spec.Pos())
		}
	}
	for _, decl := range f.Decls {
		switch d := decl.(type) {
		case *ast.FuncDecl:
			name := d.Name.Name
			if d.Recv != nil {
				if len(d.Recv.List) != 1 {
					return outline{Error: true}
				}
				name = receiver(d.Recv.List[0].Type) + "." + name
			}
			if name != "init" && name != "_" {
				result.Symbols[name] = line(d.Name.Pos())
			}
		case *ast.GenDecl:
			for _, spec := range d.Specs {
				if t, ok := spec.(*ast.TypeSpec); ok {
					result.Symbols[t.Name.Name] = line(t.Name.Pos())
				}
			}
		}
	}
	return result
}

type declaration struct {
	Line   int
	Digest string
	Calls  []string
}

type reference struct {
	Package, Name, Function string
	Line                    int
}

type index struct {
	Package      string
	Declarations map[string]declaration
	References   []reference
	Error        bool
}

func receiver(expr ast.Expr) string {
	switch e := expr.(type) {
	case *ast.Ident:
		return e.Name
	case *ast.StarExpr:
		return receiver(e.X)
	case *ast.IndexExpr:
		return receiver(e.X)
	case *ast.IndexListExpr:
		return receiver(e.X)
	case *ast.ParenExpr:
		return receiver(e.X)
	}
	return "?"
}

func declarations(f *ast.File, fs *token.FileSet) map[string]declaration {
	out := map[string]declaration{}
	record := func(id *ast.Ident, prefix string, node ast.Node, salt string) {
		fn, function := node.(*ast.FuncDecl)
		if !ast.IsExported(id.Name) && (!function || id.Name == "init" || id.Name == "_") {
			return
		}
		var buf bytes.Buffer
		// Ignore line positions, comments and formatting. Include implementation changes.
		if err := format.Node(&buf, token.NewFileSet(), node); err != nil {
			panic(err)
		}
		buf.WriteString(salt)
		entry := declaration{Line: fs.PositionFor(id.Pos(), false).Line, Digest: fmt.Sprintf("%x", sha256.Sum256(buf.Bytes()))}
		if function && fn.Body != nil {
			// Only plain calls to a package function. Cross-file names have
			// no parser object until the whole package has been resolved.
			ast.Inspect(fn.Body, func(n ast.Node) bool {
				if call, ok := n.(*ast.CallExpr); ok {
					if callee, ok := call.Fun.(*ast.Ident); ok && (callee.Obj == nil || callee.Obj.Kind == ast.Fun) {
						entry.Calls = append(entry.Calls, callee.Name)
					}
				}
				return true
			})
		}
		out[prefix+id.Name] = entry
	}
	for _, decl := range f.Decls {
		switch d := decl.(type) {
		case *ast.FuncDecl:
			prefix := ""
			if d.Recv != nil {
				prefix = receiver(d.Recv.List[0].Type) + "."
			}
			record(d.Name, prefix, d, "")
		case *ast.GenDecl:
			var last *ast.ValueSpec
			for i, spec := range d.Specs {
				switch s := spec.(type) {
				case *ast.TypeSpec:
					record(s.Name, "", s, "type")
				case *ast.ValueSpec:
					if len(s.Values) > 0 || last == nil {
						last = s
					}
					salt := d.Tok.String()
					if d.Tok == token.CONST {
						ast.Inspect(last, func(n ast.Node) bool {
							if id, ok := n.(*ast.Ident); ok && id.Name == "iota" {
								salt += strconv.Itoa(i)
							}
							return true
						})
					}
					for pos, id := range s.Names {
						record(id, "", last, salt+"#"+strconv.Itoa(pos))
					}
				}
			}
		}
	}
	return out
}

func references(f *ast.File, fs *token.FileSet, req request) []reference {
	var out []reference
	imports := map[string]string{}
	for _, imp := range f.Imports {
		full, err := strconv.Unquote(imp.Path.Value)
		if err != nil || (full != req.Module && !strings.HasPrefix(full, req.Module+"/")) {
			continue
		}
		pkg := strings.TrimPrefix(full, req.Module+"/")
		if full == req.Module {
			pkg = "."
		}
		name := req.Names[pkg]
		if name == "" {
			name = path.Base(full)
		}
		if imp.Name != nil {
			name = imp.Name.Name
		}
		// Dot and side-effect imports still count as package dependencies.
		imports[name] = pkg
		out = append(out, reference{Package: pkg, Line: fs.PositionFor(imp.Pos(), false).Line})
	}
	if len(imports) == 0 {
		return nil
	}
	for _, decl := range f.Decls {
		fn := ""
		if d, ok := decl.(*ast.FuncDecl); ok {
			fn = d.Name.Name
			if d.Recv != nil {
				fn = receiver(d.Recv.List[0].Type) + "." + fn
			}
		}
		ast.Inspect(decl, func(n ast.Node) bool {
			s, ok := n.(*ast.SelectorExpr)
			if !ok {
				return true
			}
			id, ok := s.X.(*ast.Ident)
			// The parser resolves locally shadowing names to an object.
			if ok && id.Obj == nil && imports[id.Name] != "" {
				out = append(out, reference{imports[id.Name], s.Sel.Name, fn, fs.PositionFor(s.Sel.Pos(), false).Line})
			}
			return true
		})
	}
	return out
}

func parse(filename, src string, req request) index {
	fs := token.NewFileSet()
	f, err := parser.ParseFile(fs, filename, src, 0)
	if err != nil {
		return index{Error: true}
	}
	idx := index{Package: f.Name.Name}
	if req.Module == "" {
		idx.Declarations = declarations(f, fs)
	} else {
		idx.References = references(f, fs, req)
	}
	return idx
}

func main() {
	var req request
	if err := json.NewDecoder(os.Stdin).Decode(&req); err != nil {
		panic(err)
	}
	if req.Architecture {
		result := make(map[string]outline)
		for filename, src := range req.Files {
			result[filename] = outlineFile(filename, src)
		}
		if err := json.NewEncoder(os.Stdout).Encode(result); err != nil {
			panic(err)
		}
		return
	}
	result := make(map[string]index)
	for filename, src := range req.Files {
		result[filename] = parse(filename, src, req)
	}
	if err := json.NewEncoder(os.Stdout).Encode(result); err != nil {
		panic(err)
	}
}
