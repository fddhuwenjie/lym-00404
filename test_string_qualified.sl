import string;

var s = "Hello World";
print string.len(s);
print string.substr(s, 6, 5);
print string.upper(s);
print string.lower(s);

var arr = string.split("one two three", " ");
print arr;
print string.join(arr, ",");
