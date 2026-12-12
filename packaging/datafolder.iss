// Gapbox's data folder for the uninstaller. It is {commonappdata}\Gapbox, unless the Storage page moved it: then
// config.json in {commonappdata}\Gapbox names it in "data_dir" (src/gapbox/ui/window.py set_data_dir, written by
// Python's json.dumps, so ASCII with \\, \/, \" and \uXXXX escapes). Included by installer.iss.

// The string value of Key in a flat JSON text, or '' when it is missing, not a string or not a plain path.
function GapboxJsonString(const Text, Key: String): String;
var
  I, N, Code: Integer;
begin
  Result := '';
  I := Pos('"' + Key + '"', Text);
  if I = 0 then
    Exit;
  I := I + Length(Key) + 2;
  N := Length(Text);
  while (I <= N) and ((Text[I] = ' ') or (Text[I] = #9) or (Text[I] = #13) or (Text[I] = #10)) do
    I := I + 1;
  if (I > N) or (Text[I] <> ':') then
    Exit;
  I := I + 1;
  while (I <= N) and ((Text[I] = ' ') or (Text[I] = #9) or (Text[I] = #13) or (Text[I] = #10)) do
    I := I + 1;
  if (I > N) or (Text[I] <> '"') then
    Exit;
  I := I + 1;
  while I <= N do
  begin
    if Text[I] = '"' then
      Exit;
    if Text[I] = '\' then
    begin
      I := I + 1;
      if I > N then
        Break;
      if Text[I] = 'u' then
      begin
        Code := StrToIntDef('$' + Copy(Text, I + 1, 4), -1);
        if (Code < 32) or (I + 4 > N) then
          Break;
        Result := Result + Chr(Code);
        I := I + 4;
      end
      else if (Text[I] = '\') or (Text[I] = '/') or (Text[I] = '"') then
        Result := Result + Text[I]
      else
        Break;   // \n, \t and the like never belong in a folder path
    end
    else
      Result := Result + Text[I];
    I := I + 1;
  end;
  Result := '';   // no closing quote or a bad escape
end;

// The moved data folder named by DefaultDir\config.json, or '' when there is none, it is a drive root or the default.
function GapboxMovedData(const DefaultDir: String): String;
var
  S: AnsiString;
begin
  Result := '';
  if not LoadStringFromFile(AddBackslash(DefaultDir) + 'config.json', S) then
    Exit;
  Result := RemoveBackslashUnlessRoot(GapboxJsonString(String(S), 'data_dir'));
  if (Length(Result) <= 3) or (CompareText(Result, RemoveBackslash(DefaultDir)) = 0) then
    Result := '';
end;

procedure GapboxRemoveItem(const Path: String);
begin
  if DirExists(Path) then
    DelTree(Path, True, True, True)
  else if FileExists(Path) then
    DeleteFile(Path);
end;

// A folder named Gapbox is Gapbox's own (the Storage page makes <drive>:\Gapbox) and goes whole; any other folder
// loses only what Gapbox writes there (src/gapbox/paths.py), and is removed only when that leaves it empty.
procedure GapboxRemoveData(const Dir: String);
begin
  if CompareText(ExtractFileName(Dir), 'Gapbox') = 0 then
  begin
    DelTree(Dir, True, True, True);
    Exit;
  end;
  GapboxRemoveItem(Dir + '\cache');
  GapboxRemoveItem(Dir + '\config.json');
  GapboxRemoveItem(Dir + '\config.tmp');
  GapboxRemoveItem(Dir + '\drivers');
  GapboxRemoveItem(Dir + '\drop');
  GapboxRemoveItem(Dir + '\images');
  GapboxRemoveItem(Dir + '\logs');
  GapboxRemoveItem(Dir + '\run');
  GapboxRemoveItem(Dir + '\saves');
  GapboxRemoveItem(Dir + '\secrets');
  GapboxRemoveItem(Dir + '\sessions');
  GapboxRemoveItem(Dir + '\stage');
  RemoveDir(Dir);
end;
