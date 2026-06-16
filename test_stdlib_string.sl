import string (len, substr, upper, lower, split, join);

print len("hello");
print substr("hello world", 0, 5);
print upper("hello");
print lower("WORLD");
var parts = split("a,b,c", ",");
print parts;
var joined = join(parts, "-");
print joined;
